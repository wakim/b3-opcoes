"""F19.0 — sondagens S9 (cobertura da IV, só lake) e S10 (classificação setorial da B3).

Uso (na raiz do projeto, dentro do container `test`):

    podman compose stop app prepare-watch
    MSYS_NO_PATHCONV=1 podman compose run --rm test python scripts/f19_probe.py
    podman compose up -d app prepare-watch

O script **não importa `b3o`**: a regra do fallback da F19.10 é recalculada com
DuckDB direto nos Parquets e aritmética stdlib (a mesma de `derive/atm.py`).
Nada é gravado no lake; só `data/out/`. Nenhum limiar é ajustado depois de ver
o resultado — os critérios abaixo estão escritos antes da execução.

S9 (F19.10 / ADR-109) — decisão do dono de 03/12/2026
    Três leituras são **medidas**, mas só a **estrita é autoritativa**:
      - estrita: `forward_method ∈ {crossing, two_pairs}`, cruzamento do ATM
        (o forward dentro da faixa de strikes, `w` em `ln(K/F)` cruza `x = 0`)
        e ≥ 5 strikes distintos com IV;
      - forward_qualquer_metodo: mesma regra, aceitando `carry`/`ols`;
      - sem_exigir_forward: nenhum forward; strike mais perto do spot (que o
        lake guarda em centavos) com IV e ≥ 5 strikes no vencimento.
    Em todas, o vencimento é o de `|t − 30/252|` mínimo (empate → menor `t`).
    O gatilho é **≥ 20 papéis distintos em 02/12/2026**. A estrita deu 15 e
    **não passa** — o dono cortou a F19.10 sem baixar o limiar; a ação gravada
    é "F19.10 cortado (modelo 11 não sobe)". As outras duas são registro de
    por que a escolha importa (`autorizada: false`), nunca candidatas ao corte.

S10 (F19.13 / ADR-111)
    Fonte oficial: SPA de Empresas Listadas da B3 → `GetDownloadIndustryClassification`
    (XLSX). A URL estática `ClassifSetorial.zip` é sondada como secundária e
    seu nome registra a data da versão. Cobertura medida contra o universo do
    `prepare_state` e contra as linhas com IV da sessão recorte. Nenhum setor é
    inferido de nome ou ticker: só o código de 4 letras da planilha oficial.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import re
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import httpx

LAKE = Path(os.environ.get("B3_DATA_DIR", "/data"))
OUT = LAKE / "out"
DEFAULT_OUT = OUT / "f19-fontes-2026-12-03.json"
YEARS = (2024, 2025, 2026)
TARGET_T = 30 / 252
MIN_STRIKES = 5
TRIGGER_PAPERS = 20
SESSION = date(2026, 12, 2)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
LISTED_BASE = "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/"
LISTED_PAGE = "https://sistemaswebb3-listados.b3.com.br/listedCompaniesPage/classification?language=pt-br"
TERMS_PAGE = "https://www.b3.com.br/pt_br/produtos-e-servicos/negociacao/renda-variavel/acoes/consultas/classificacao-setorial/"
STATIC_ZIP = "https://bvmf.bmfbovespa.com.br/InstDados/InformacoesEmpresas/ClassifSetorial.zip"
PARITY_CROSSINGS = frozenset({"crossing", "two_pairs"})


def parquet(table: str, year: int) -> str:
    return str(LAKE / table / f"year={year}" / "part-0.parquet")


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    con.execute("SET temp_directory='/tmp/duckdb_f19'")
    return con


def variance_at_zero(
    strikes: list[float], ivs: list[float], forward: float, t: float
) -> float | None:
    """`w₀` em `x = ln(K/F) = 0`: mesma aritmética de `derive/atm.py`.

    `None` quando o forward está fora da faixa de strikes (não há cruzamento
    do ATM e extrapolar é proibido). Strikes são centavos, IV é % a.a.
    """
    xs = [math.log(s / forward) for s in strikes]
    ws = [(iv / 100.0) ** 2 * t for iv in ivs]
    if xs[0] > 0.0 or xs[-1] < 0.0:
        return None
    for i in range(len(xs) - 1):
        if xs[i] <= 0.0 <= xs[i + 1]:
            span = xs[i + 1] - xs[i]
            if span <= 0.0:
                return ws[i]
            return ws[i] + (ws[i + 1] - ws[i]) * ((-xs[i]) / span)
    return ws[-1]


def atm_iv(strikes: list[float], ivs: list[float], forward: float, t: float) -> float | None:
    w0 = variance_at_zero(strikes, ivs, forward, t)
    if w0 is None or not math.isfinite(w0) or w0 < 0.0:
        return None
    iv = 100.0 * math.sqrt(w0 / t)
    return iv if math.isfinite(iv) else None


def probe_s9(session: date) -> dict[str, Any]:
    con = connect()
    per_year: dict[str, Any] = {}
    session_detail: dict[str, Any] = {}
    sets_by_year: dict[int, dict[str, set[tuple[date, str]]]] = {}
    t_start = time.perf_counter()

    for year in YEARS:
        underlying_rows = con.execute(
            "SELECT refdate, underlying, iv_atm_30d, spot FROM read_parquet($u)",
            {"u": parquet("metrics_underlying", year)},
        ).fetchall()
        nulls = [(d, tick, spot) for d, tick, iv, spot in underlying_rows if iv is None]
        con.execute(
            "CREATE OR REPLACE TABLE target(refdate DATE, underlying VARCHAR, spot DOUBLE)"
        )
        con.executemany("INSERT INTO target VALUES (?, ?, ?)", nulls)
        # option -> papel pelo ISIN do ativo-objeto (nunca pelo prefixo do ticker),
        # a mesma regra do `_screen_option_map` do QueryService.
        con.execute(
            "CREATE OR REPLACE TABLE raw_year AS"
            " SELECT refdate, ticker, tpmerc, isin_underlying FROM read_parquet($raw)",
            {"raw": parquet("raw_cotahist", year)},
        )

        sql = """
        WITH spot AS (
            SELECT refdate, isin_underlying,
                   arg_max(ticker, CASE WHEN tpmerc = '010' THEN 2 ELSE 1 END) AS ticker
            FROM raw_year
            WHERE tpmerc IN ('010', '020') AND isin_underlying <> ''
            GROUP BY 1, 2
        ), option_map AS (
            SELECT DISTINCT o.refdate, o.ticker AS option_ticker, s.ticker AS underlying
            FROM raw_year o
            JOIN spot s ON s.refdate = o.refdate AND s.isin_underlying = o.isin_underlying
            WHERE o.tpmerc IN ('070', '080') AND o.isin_underlying <> ''
        ), by_strike AS (
            SELECT m.refdate, p.underlying, m.maturity, m.strike, avg(m.iv) AS iv
            FROM read_parquet($series) m
            JOIN option_map p ON p.refdate = m.refdate AND p.option_ticker = m.ticker
            WHERE m.strike > 0 AND m.iv IS NOT NULL AND isfinite(m.iv)
            GROUP BY 1, 2, 3, 4
        ), by_mat AS (
            SELECT refdate, underlying, maturity, count(*) AS n_strikes,
                   list(strike ORDER BY strike) AS strikes,
                   list(iv ORDER BY strike) AS ivs
            FROM by_strike GROUP BY 1, 2, 3
        )
        SELECT b.refdate, b.underlying, t.spot, b.maturity, tm.t, tm.forward,
               tm.forward_method, b.n_strikes, b.strikes, b.ivs
        FROM target t
        JOIN by_mat b ON b.refdate = t.refdate AND b.underlying = t.underlying
        JOIN read_parquet($term) tm
          ON tm.refdate = b.refdate AND tm.underlying = b.underlying
         AND tm.maturity = b.maturity
        WHERE tm.t > 0 AND isfinite(tm.t)
        """
        candidates = con.execute(
            sql,
            {"series": parquet("metrics_series", year), "term": parquet("metrics_term", year)},
        ).fetchall()

        by_paper: dict[tuple[date, str], list[tuple]] = defaultdict(list)
        for row in candidates:
            by_paper[(row[0], row[1])].append(row)

        gained: dict[tuple[date, str], dict[str, Any]] = {}  # qualquer método: não autorizado
        gained_parity: dict[tuple[date, str], dict[str, Any]] = {}  # estrita: autoritativa
        gained_no_forward: dict[tuple[date, str], dict[str, Any]] = {}  # não autorizado
        reasons: Counter[str] = Counter()
        for key, rows in by_paper.items():
            best = None  # forward por qualquer método
            best_parity = None  # estrita
            best_no_forward = None
            for _d, _tick, spot, maturity, t, forward, method, n, strikes, ivs in rows:
                if n < MIN_STRIKES:
                    reasons["few_strikes"] += 1
                    continue
                strikes = list(strikes)
                ivs = list(ivs)
                score = (abs(t - TARGET_T), t)
                if forward is not None and forward > 0:
                    value = atm_iv(strikes, ivs, forward, t)
                    if value is None:
                        reasons["no_atm_crossing"] += 1
                    else:
                        item = {
                            "iv_atm_fallback_pct": round(value, 6),
                            "maturity": maturity.isoformat(),
                            "t": round(t, 9),
                            "forward_cents": round(forward, 6),
                            "forward_method": method,
                            "n_strikes": n,
                        }
                        if best is None or score < best[0]:
                            best = (score, item)
                        if method in PARITY_CROSSINGS and (
                            best_parity is None or score < best_parity[0]
                        ):
                            best_parity = (score, item)
                # Leitura sem forward: strike mais perto do spot (o lake guarda
                # `spot` em centavos), sem extrapolar IV e sem usar paridade.
                if spot is not None and math.isfinite(spot) and spot > 0:
                    j = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
                    item = {
                        "iv_atm_fallback_pct": round(ivs[j], 6),
                        "maturity": maturity.isoformat(),
                        "t": round(t, 9),
                        "strike_nearest_spot_cents": strikes[j],
                        "n_strikes": n,
                    }
                    if best_no_forward is None or score < best_no_forward[0]:
                        best_no_forward = (score, item)
            if best is not None:
                gained[key] = best[1]
            if best_parity is not None:
                gained_parity[key] = best_parity[1]
            if best_no_forward is not None:
                gained_no_forward[key] = best_no_forward[1]

        def summary(group: dict[tuple[date, str], dict[str, Any]]) -> dict[str, int]:
            return {
                "sessions": len(group),
                "papers": len({tick for _d, tick in group}),
            }

        per_year[str(year)] = {
            "paper_sessions_total": len(underlying_rows),
            "paper_sessions_null_iv": len(nulls),
            "leituras": {
                "estrita": summary(gained_parity),
                "forward_qualquer_metodo": summary(gained),
                "sem_exigir_forward": summary(gained_no_forward),
            },
            "candidate_maturities_rejected": dict(sorted(reasons.items())),
        }
        sets_by_year[year] = {
            "estrita": set(gained_parity),
            "forward_qualquer_metodo": set(gained),
            "sem_exigir_forward": set(gained_no_forward),
        }
        if year == session.year:
            session_detail = {
                "session": session.isoformat(),
                "paper_sessions_null_iv": sum(
                    1 for d, _tick, _spot in nulls if d == session
                ),
                "leituras": {},
            }
            for name, group in (
                ("estrita", gained_parity),
                ("forward_qualquer_metodo", gained),
                ("sem_exigir_forward", gained_no_forward),
            ):
                on_day = {k: v for k, v in group.items() if k[0] == session}
                session_detail["leituras"][name] = {
                    "paper_sessions_gained": len(on_day),
                    "papers_gained": len({tick for _d, tick in on_day}),
                    "papers": sorted({tick for _d, tick in on_day}),
                }

    con.close()

    def counts(name: str, key: str) -> dict[str, int]:
        return {
            str(year): per_year[str(year)]["leituras"][name][key] for year in YEARS
        }

    def papers(name: str) -> list[str]:
        return session_detail["leituras"][name]["papers"]

    day_sets = {
        name: {tick for d, tick in keys if d == session}
        for name, keys in sets_by_year[session.year].items()
    }
    strict_set = day_sets["estrita"]
    any_method_set = day_sets["forward_qualquer_metodo"]
    estrita_count = len(papers("estrita"))
    passed = estrita_count >= TRIGGER_PAPERS
    leituras: dict[str, Any] = {
        "estrita": {
            "autorizada": True,
            "gatilho": TRIGGER_PAPERS,
            "papeis_2026_12_02": estrita_count,
            "papeis_2026_12_02_lista": papers("estrita"),
            "papel_sessoes_por_ano": counts("estrita", "sessions"),
            "papeis_distintos_por_ano": counts("estrita", "papers"),
            "passa": passed,
        },
        "forward_qualquer_metodo": {
            "autorizada": False,
            "gatilho": TRIGGER_PAPERS,
            "observacao": (
                "inclui carry/ols; leitura usada pelo script antes da correcao, "
                "nao autorizada pelo dono"
            ),
            "papeis_2026_12_02": len(papers("forward_qualquer_metodo")),
            "papel_sessoes_por_ano": counts("forward_qualquer_metodo", "sessions"),
            "papeis_distintos_por_ano": counts("forward_qualquer_metodo", "papers"),
            "passa": len(papers("forward_qualquer_metodo")) >= TRIGGER_PAPERS,
        },
        "sem_exigir_forward": {
            "autorizada": False,
            "gatilho": TRIGGER_PAPERS,
            "observacao": (
                "strike ATM com IV + >=5 strikes no vencimento; duas variantes de "
                "ATM (strike mais perto do spot em centavos e |delta| mais perto "
                "de 0,5) deram as mesmas contagens"
            ),
            "papeis_2026_12_02": len(papers("sem_exigir_forward")),
            "papel_sessoes_por_ano": counts("sem_exigir_forward", "sessions"),
            "papeis_distintos_por_ano": counts("sem_exigir_forward", "papers"),
            "passa": len(papers("sem_exigir_forward")) >= TRIGGER_PAPERS,
        },
        "intersecao_2026_12_02": {
            "estrita_dentro_de_qualquer_metodo": len(strict_set & any_method_set),
            "estrita_menos_qualquer_metodo": len(strict_set - any_method_set),
            "qualquer_metodo_menos_estrita": len(any_method_set - strict_set),
        },
    }
    return {
        "regra_autoritativa": {
            "leitura": "estrita",
            "condicoes": (
                "vencimento de |t - 30/252| minimo com forward_method em "
                "{crossing,two_pairs}, cruzamento do ATM (F dentro da faixa de "
                "strikes) e >= 5 strikes distintos com IV"
            ),
            "decisao": (
                "dono em 03/12/2026 (ADR-109): usar a leitura estrita e cortar, "
                "sem baixar o limiar"
            ),
            "fonte": "PLAN.md F19.10 / docs/decisoes.md ADR-109 / docs/contratos/f19.md",
        },
        "leituras": leituras,
        "correcao": (
            "a versao anterior dizia que a variante de 15 'tambem passava' e que "
            "o veredito nao mudava: falso, 15 < 20; os numeros acima substituem "
            "os anteriores, sem campo de historico"
        ),
        "veredito": {
            "gatilho_papéis": TRIGGER_PAPERS,
            "regra": "estrita",
            "papéis_ganhos_2026_12_02": estrita_count,
            "passou": passed,
            "acao": (
                "F19.10 cortado (modelo 11 nao sobe)"
                if not passed
                else "F19.10 roda (modelo 11 + backfill)"
            ),
            "model_version": 10,
        },
        "seconds": round(time.perf_counter() - t_start, 3),
    }


def fetch(client: httpx.Client, url: str) -> httpx.Response:
    last: Exception | None = None
    for attempt in range(3):
        try:
            response = client.get(url)
            if response.status_code == 200 and response.content:
                return response
            last = RuntimeError(f"HTTP {response.status_code}, {len(response.content)} bytes")
        except httpx.HTTPError as exc:  # sonda: registra e tenta de novo
            last = exc
        time.sleep(2 * (attempt + 1))
    raise last if last is not None else RuntimeError("sem resposta")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def parse_xlsx(data: bytes) -> dict[str, dict[str, str]]:
    """Lê o XLSX oficial com stdlib; colunas B/C/D/E/F, cabeçalhos repetidos.

    `SETOR`/`SUBSETOR`/`SEGMENTO` são preenchidos só na primeira linha do
    bloco; carrega o último valor não vazio. A linha de cabeçalho repetida
    (`F = CÓDIGO`) é descartada. Nenhum setor é inferido de nome ou ticker.
    """
    x = zipfile.ZipFile(io.BytesIO(data))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    strings: list[str] = []
    if "xl/sharedStrings.xml" in x.namelist():
        root = ET.fromstring(x.read("xl/sharedStrings.xml"))
        strings = [
            "".join(t.text or "" for t in si.iter(f"{ns}t"))
            for si in root.findall(f"{ns}si")
        ]
    sheet = x.read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet)
    rows: list[dict[str, str]] = []
    for row in root.iter(f"{ns}row"):
        cells: dict[str, str] = {}
        for cell in row.findall(f"{ns}c"):
            value_node = cell.find(f"{ns}v")
            value = "" if value_node is None else (value_node.text or "")
            if cell.get("t") == "s" and value:
                value = strings[int(value)]
            col = re.match(r"[A-Z]+", cell.get("r") or "")
            if col:
                cells[col.group(0)] = value.strip()
        rows.append(cells)
    codes: dict[str, dict[str, str]] = {}
    sector = subsector = segment = ""
    skipped = 0
    for cells in rows[2:]:
        if cells.get("B"):
            sector = cells["B"]
        if cells.get("C"):
            subsector = cells["C"]
        if cells.get("D"):
            segment = cells["D"]
        code = cells.get("F", "")
        if not code:
            continue
        if code.upper() in {"CÓDIGO", "CODIGO"}:
            skipped += 1
            continue
        codes[code] = {
            "setor": sector,
            "subsetor": subsector,
            "segmento": segment,
            "emissor": cells.get("E", ""),
            "segmento_negociacao": cells.get("G", ""),
        }
    return codes


def probe_s10(session: date) -> dict[str, Any]:
    out_dir = OUT / f"f19-s10-{session.isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = base64.b64encode(
        json.dumps({"language": "pt-br"}, separators=(",", ":")).encode()
    ).decode()
    urls = {
        "proxy_download": LISTED_BASE + "GetDownloadIndustryClassification/" + payload,
        "proxy_tree": LISTED_BASE + "GetIndustryClassification/" + payload,
        "static_zip": STATIC_ZIP,
        "page": LISTED_PAGE,
        "terms_page": TERMS_PAGE,
    }
    evidence: dict[str, Any] = {}
    client = httpx.Client(
        headers={"User-Agent": UA, "Accept": "*/*"},
        timeout=httpx.Timeout(120.0, connect=30.0),
        follow_redirects=True,
    )
    for name, url in urls.items():
        response = fetch(client, url)
        raw_path = out_dir / f"{name}.bin"
        raw_path.write_bytes(response.content)
        evidence[name] = {
            "url": url,
            "http": response.status_code,
            "bytes": len(response.content),
            "sha256": sha(response.content),
            "content_type": response.headers.get("content-type"),
            "last_modified": response.headers.get("last-modified"),
            "date_header": response.headers.get("date"),
            "raw": str(raw_path.relative_to(LAKE)),
        }
    terms_text = (out_dir / "terms_page.bin").read_bytes().decode("utf-8", errors="replace")
    idx = terms_text.lower().find("vedada a coleta automatizada")
    evidence["terms_warning"] = idx >= 0
    evidence["terms_quote"] = (
        " ".join(terms_text[idx:idx + 260].split()) if idx >= 0 else None
    )
    evidence["weekly_update_declared"] = "atualizada semanalmente" in terms_text.lower()
    client.close()

    codes = parse_xlsx((out_dir / "proxy_download.bin").read_bytes())
    static_data = (out_dir / "static_zip.bin").read_bytes()
    static_inner = zipfile.ZipFile(io.BytesIO(static_data)).namelist()[0]
    tree = json.loads((out_dir / "proxy_tree.bin").read_bytes().decode("utf-8"))

    state = json.loads((LAKE / "prepare_state.json").read_text(encoding="utf-8"))
    universe: list[str] = list(state["universe"])
    matched = {ticker: codes.get(ticker[:4]) for ticker in universe}

    con = connect()
    rows = con.execute(
        "SELECT underlying, iv_atm_30d FROM read_parquet($u) WHERE refdate = DATE '2026-12-02'",
        {"u": parquet("metrics_underlying", 2026)},
    ).fetchall()
    con.close()
    iv_papers = [ticker for ticker, iv in rows if iv is not None]
    iv_match = [ticker for ticker in iv_papers if codes.get(ticker[:4])]
    iv_miss = [ticker for ticker in iv_papers if not codes.get(ticker[:4])]

    sector_counts: Counter[str] = Counter(
        codes[ticker[:4]]["setor"] for ticker in iv_match
    )
    group_sizes = {
        sector: sum(
            1 for ticker in iv_papers if codes.get(ticker[:4], {}).get("setor") == sector
        )
        for sector in sorted({c["setor"] for c in codes.values()})
    }
    status = "fail"
    if (
        evidence["proxy_download"]["http"] == 200
        and len(codes) >= 300
        and len(iv_match) == len(iv_papers)
        and len(set(c["setor"] for c in codes.values())) >= 10
    ):
        status = "ok"
    elif evidence["proxy_download"]["http"] == 200 and len(codes) >= 100:
        status = "partial"

    return {
        "status": status,
        "status_medido": status,
        "status_rule": (
            "ok se HTTP 200 + >= 300 codigos + >= 10 setores + todos os papeis com IV casarem; "
            "partial se HTTP 200 + >= 100 codigos; fail otherwise"
        ),
        "source_found": evidence["proxy_download"]["http"] == 200 and len(codes) >= 100,
        "autorizacao_dono": {
            "data": "2026-12-03",
            "autorizado": True,
            "escopo": (
                "coleta automatizada da classificacao setorial da B3, com aceitação "
                "explicita do risco de a pagina oficial vedar coleta automatizada "
                "inclusive por IA"
            ),
            "url": LISTED_BASE + "GetDownloadIndustryClassification/"
            + '<b64 de {"language":"pt-br"}>',
            "formato": (
                "XLSX em application/octet-stream; 353 codigos; 11 setores; "
                "codigo = raiz de 4 letras"
            ),
            "periodicidade": (
                "semanal, acompanhando a atualizacao declarada pela fonte"
            ),
            "cobertura": {
                "universo": f"{sum(1 for v in matched.values() if v is not None)}/{len(universe)}",
                "com_iv": f"{len(iv_match)}/{len(iv_papers)}",
                "setores_com_3_ou_mais_papeis_com_iv": sum(
                    1 for n in group_sizes.values() if n >= 3
                ),
            },
            "na_resposta": (
                "sector_snapshot_on (data do snapshot) em toda resposta com "
                "iv_rel_sector_pts"
            ),
            "regra": (
                "nada de setor derivado de nome ou ticker; papel sem setor "
                "(BOVA11/IBOV11/SMAL11) -> null + flag"
            ),
        },
        "pendencia": (
            "sem pendencia: F19.13 autorizada pelo dono em 03/12/2026; "
            "implementacao e de outro pacote"
        ),
        "urls": urls,
        "evidence": evidence,
        "format": "XLSX dentro de application/octet-stream (proxy); ZIP com XLSX na URL estatica",
        "columns": [
            "SETOR",
            "SUBSETOR",
            "SEGMENTO",
            "EMISSOR/NOME DE PREGÃO",
            "CÓDIGO",
            "SEGMENTO DE NEGOCIAÇÃO",
        ],
        "code_key": "codigo de 4 letras (raiz do ticker); um codigo cobre as classes do papel",
        "codes": len(codes),
        "sectors": sorted({c["setor"] for c in codes.values()}),
        "tree_sectors": len(tree) if isinstance(tree, list) else None,
        "static_zip_inner_filename": static_inner,
        "coverage": {
            "universe_session": state.get("universe_session"),
            "universe_papers": len(universe),
            "universe_matched": sum(1 for value in matched.values() if value is not None),
            "universe_unmatched": sum(1 for value in matched.values() if value is None),
            "unmatched_papers": sorted(t for t, v in matched.items() if v is None),
            "metrics_underlying_rows_2026_12_02": len(rows),
            "papers_with_iv_2026_12_02": len(iv_papers),
            "iv_papers_matched": len(iv_match),
            "iv_papers_unmatched": iv_miss,
            "iv_sector_counts": dict(sorted(sector_counts.items())),
            "iv_papers_per_sector": group_sizes,
            "sectors_with_ge_3_papers_with_iv": sum(1 for n in group_sizes.values() if n >= 3),
        },
        "limits": [
            "a classificacao e de EMPRESAS listadas: FII, ETF, BDR, unit e IBOV11 "
            "nao tem setor nesta fonte",
            "o arquivo nao traz data/versao explicita; o cabecalho da pagina "
            "declara atualizacao semanal",
            "a URL estatica e antiga (nome do arquivo com data 15-09-2022): "
            "usar o proxy como primaria",
            "o dono autorizou a coleta automatizada em 03/12/2026, aceitando o risco "
            "dos termos da B3; snapshot semanal e sector_snapshot_on na resposta",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default="S9,S10", help="S9, S10 ou S9,S10")
    parser.add_argument("--session", default=SESSION.isoformat())
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    session = date.fromisoformat(args.session)
    only = {item.strip().upper() for item in args.only.split(",")}
    report: dict[str, Any] = {
        "phase": "F19.0",
        "date": date.today().isoformat(),
        "data_dir": str(LAKE),
        "script": "backend/scripts/f19_probe.py",
        "session_cut": session.isoformat(),
    }
    if "S9" in only:
        report["S9"] = probe_s9(session)
    if "S10" in only:
        report["S10"] = probe_s10(session)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    out.write_text(payload, encoding="utf-8")
    s9 = report.get("S9", {})
    leituras = s9.get("leituras", {})
    print(json.dumps({
        "out": str(out),
        "S9_veredito": s9.get("veredito"),
        "S9_regra_autoritativa": s9.get("regra_autoritativa", {}).get("leitura"),
        "S9_leituras": {
            name: {
                "papeis_2026_12_02": v["papeis_2026_12_02"],
                "papel_sessoes_por_ano": v["papel_sessoes_por_ano"],
                "passa": v["passa"],
                "autorizada": v["autorizada"],
            }
            for name, v in leituras.items()
            if isinstance(v, dict) and "autorizada" in v
        },
        "S10_status": report.get("S10", {}).get("status"),
        "S10_autorizado": report.get("S10", {}).get("autorizacao_dono", {}).get(
            "autorizado"
        ),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
