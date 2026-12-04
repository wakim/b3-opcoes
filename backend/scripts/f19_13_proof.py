"""F19.13 — prova independente do mapa papel→setor e da `iv_rel_sector_pts`.

**Não importa `b3o`**: o XLSX é lido com regex sobre o `sheet1.xml` (parser
próprio, diferente do `ElementTree` do produto), a mediana do setor é recalculada
com `statistics.median` sobre o `metrics_underlying` (DuckDB direto) e o número
publicado é conferido contra a API HTTP.

Uso (no serviço `test`, com a app no ar):

    podman compose run --rm test python scripts/f19_13_proof.py
    podman compose run --rm test python scripts/f19_13_proof.py --session 2026-12-02

Grava `data/out/f19-13-<hoje>/{proof.json,xlsx_check.json,api_check.json}` e
imprime `[PASS]/[FAIL]` por checagem. Exit 1 se qualquer FAIL.

O que é conferido:

1. mapa × XLSX oficial: 353/353 linhas iguais (`code/setor/subsetor/segmento/
   emissor/segmento_negociacao`), SHA-256 do bruto == `source_sha256` gravado,
   `snapshot_on` único;
2. mediana do setor de cada papel de controle, recalculada por fora (todos os
   papéis de `metrics_underlying` da sessão, `model_version` da sessão, mediana
   incluindo o próprio papel, `n >= 3`) — |Δ| ≤ 1e-6 contra `iv_rel_sector_pts`
   da API e contra os números ratificados na aceitação;
3. `sector_snapshot_on` presente em **toda** linha de `screen?include=relative`
   (página de 60) e no `context` de cada papel de controle;
4. flags: `sector_unmapped` (BOVA11/SMAL11), `sector_too_small` (ABEV3/HYPE3),
   `no_paper_iv` (PETR3) e `n = 3` publica (EMBJ3 = 0,0).

Se o XLSX baixado tiver outro SHA-256 que o ratificado, os números da §6.2 do
plano mudam: o relatório registra o novo e o diff de classificação — o script
**não** ajusta a API para reproduzir os antigos.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import math
import os
import re
import statistics
import sys
import time
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import httpx

LAKE = Path(os.environ.get("B3_DATA_DIR", "/data"))
HTTP_BASE = os.environ.get("B3_HTTP_URL", "http://app:8083").rstrip("/")
SESSION = date(2026, 12, 2)
TOL = 1e-6

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
URL = (
    "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/"
    "GetDownloadIndustryClassification/eyJsYW5ndWFnZSI6InB0LWJyIn0="
)

CODE_RE = re.compile(r"^[A-Z0-9]{4}$")
SUFFIX_RE = re.compile(r"^\d{1,2}$")
ROW_RE = re.compile(r"<row\b[^>]*\br=\"(\d+)\"[^>]*>(.*?)</row>", re.DOTALL)
CELL_RE = re.compile(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", re.DOTALL)
ATTR_RE = re.compile(r"(\w+)=\"([^\"]*)\"")
VALUE_RE = re.compile(r"<v>(.*?)</v>", re.DOTALL)
TEXT_RE = re.compile(r"<t\b[^>]*>(.*?)</t>", re.DOTALL)
SI_RE = re.compile(r"<si>(.*?)</si>", re.DOTALL)
COL_RE = re.compile(r"^([A-Z]+)")
HEADER_CODES = {"CÓDIGO", "CODIGO"}

CONTROLS = ["PETR4", "ITUB4", "B3SA3", "EMBJ3", "ABEV3", "HYPE3", "PETR3", "BOVA11", "SMAL11"]

EXPECTED_VALUE = {
    "PETR4": -8.505529,
    "ITUB4": -6.595246,
    "B3SA3": 8.615119,
    "EMBJ3": 0.0,
}
EXPECTED_FLAG = {
    "BOVA11": "sector_unmapped",
    "SMAL11": "sector_unmapped",
    "ABEV3": "sector_too_small",
    "HYPE3": "sector_too_small",
    "PETR3": "no_paper_iv",
}

RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    RESULTS.append((bool(ok), label, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


# --------------------------------------------------------------------------- XLSX


def parse_xlsx_regex(data: bytes) -> dict[str, Any]:
    """Parser independente: regex no `sheet1.xml` (não usa `ElementTree`)."""
    archive = zipfile.ZipFile(io.BytesIO(data))
    shared: list[str] = []
    if "xl/sharedStrings.xml" in archive.namelist():
        text = archive.read("xl/sharedStrings.xml").decode("utf-8-sig")
        for block in SI_RE.findall(text):
            shared.append(html.unescape("".join(TEXT_RE.findall(block))))
    sheet = archive.read("xl/worksheets/sheet1.xml").decode("utf-8-sig")

    rows: list[dict[str, str]] = []
    numbers: list[int] = []
    for number, body in ROW_RE.findall(sheet):
        cells: dict[str, str] = {}
        for attrs, inner in CELL_RE.findall(body):
            attributes = dict(ATTR_RE.findall(attrs))
            reference = attributes.get("r") or ""
            match = COL_RE.match(reference)
            if not match:
                continue
            value = ""
            if attributes.get("t") == "inlineStr":
                value = html.unescape("".join(TEXT_RE.findall(inner)))
            else:
                found = VALUE_RE.search(inner)
                if found:
                    value = html.unescape(found.group(1))
                    if attributes.get("t") == "s" and value:
                        value = shared[int(value)]
            cells[match.group(1)] = value.strip()
        rows.append(cells)
        numbers.append(int(number))

    codes: dict[str, dict[str, str]] = {}
    setor = subsetor = segmento = ""
    bad: list[str] = []
    duplicated: list[str] = []
    incomplete: list[int] = []
    header_rows = 0
    empty_rows = 0
    unnamed = 0
    blocks = 0
    block_started = False
    discard = False
    in_table = False
    for cells, number in zip(rows, numbers, strict=True):
        column_f = cells.get("F", "").strip().upper()
        column_e = cells.get("E", "").strip().upper()
        if column_f in HEADER_CODES or column_e == "NOME DE PREGÃO":
            in_table = True
            setor = subsetor = segmento = ""
            block_started = False
            discard = False
            if blocks >= 1:
                header_rows += 1
            continue
        if not in_table:
            continue
        if not any(value.strip() for value in cells.values()):
            empty_rows += 1
            continue
        if not block_started:
            block_started = True
            blocks += 1
            if not cells.get("B", "").strip():
                incomplete.append(number)
                discard = True
        if discard:
            continue
        if cells.get("B", "").strip():
            setor = cells["B"].strip()
        if cells.get("C", "").strip():
            subsetor = cells["C"].strip()
        if cells.get("D", "").strip():
            segmento = cells["D"].strip()
        code = column_f
        if not code:
            unnamed += 1
            continue
        if not CODE_RE.match(code):
            bad.append(code)
            continue
        if code in codes:
            duplicated.append(code)
            continue
        codes[code] = {
            "setor": setor,
            "subsetor": subsetor,
            "segmento": segmento,
            "emissor": cells.get("E", "").strip(),
            "segmento_negociacao": cells.get("G", "").strip(),
        }
    return {
        "codes": codes,
        "counts": {
            "codes": len(codes),
            "sectors": len({item["setor"] for item in codes.values()}),
            "subsectors": len(
                {
                    (item["setor"], item["subsetor"])
                    for item in codes.values()
                    if item["subsetor"]
                }
            ),
            "segments": len(
                {
                    (item["setor"], item["subsetor"], item["segmento"])
                    for item in codes.values()
                    if item["segmento"]
                }
            ),
            "blocks": blocks,
            "header_rows": header_rows,
            "empty_rows": empty_rows,
            "bad_codes": bad,
            "duplicate_codes": duplicated,
            "incomplete_blocks": incomplete,
            "unnamed_rows": unnamed,
        },
    }


def code_of(ticker: str, codes: set[str]) -> str | None:
    text = ticker.strip().upper()
    if not text:
        return None
    if text in codes:
        return text
    if len(text) > 4 and SUFFIX_RE.fullmatch(text[4:]) and text[:4] in codes:
        return text[:4]
    return None


# ------------------------------------------------------------------------- dados


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET memory_limit='900MB'")
    return con


def read_map() -> list[dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute(
            "SELECT code, setor, subsetor, segmento, emissor, segmento_negociacao, "
            "CAST(snapshot_on AS VARCHAR), source_sha256, source, CAST(fetched_on AS VARCHAR) "
            "FROM read_parquet($map) ORDER BY code",
            {"map": str(LAKE / "sector_map" / "part-0.parquet")},
        ).fetchall()
    finally:
        con.close()
    return [
        {
            "code": row[0],
            "setor": row[1],
            "subsetor": row[2],
            "segmento": row[3],
            "emissor": row[4],
            "segmento_negociacao": row[5],
            "snapshot_on": row[6],
            "source_sha256": row[7],
            "source": row[8],
            "fetched_on": row[9],
        }
        for row in rows
    ]


def session_ivs(session: date) -> tuple[int, dict[str, float | None]]:
    con = connect()
    path = str(LAKE / "metrics_underlying" / f"year={session.year}" / "part-0.parquet")
    try:
        versions = con.execute(
            "SELECT DISTINCT model_version FROM read_parquet($m) WHERE refdate = $d",
            {"m": path, "d": session},
        ).fetchall()
        rows = con.execute(
            "SELECT underlying, iv_atm_30d FROM read_parquet($m) WHERE refdate = $d "
            "ORDER BY underlying",
            {"m": path, "d": session},
        ).fetchall()
    finally:
        con.close()
    versions_set = sorted(row[0] for row in versions)
    return (versions_set[0] if len(versions_set) == 1 else -1), {
        row[0]: row[1] for row in rows
    }


def medians_by_sector(
    codes: dict[str, dict[str, str]], ivs: dict[str, float | None]
) -> dict[str, list[float]]:
    groups: dict[str, list[float]] = {}
    for paper, value in ivs.items():
        code = code_of(paper, set(codes))
        if code is None or value is None or not math.isfinite(float(value)):
            continue
        groups.setdefault(codes[code]["setor"], []).append(float(value))
    return groups


def api_get(path: str) -> dict[str, Any]:
    with httpx.Client(timeout=httpx.Timeout(180.0, connect=20.0)) as client:
        response = client.get(f"{HTTP_BASE}{path}")
        response.raise_for_status()
        return response.json()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=LAKE)
    parser.add_argument("--session", default=SESSION.isoformat())
    parser.add_argument("--http", default=HTTP_BASE)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    session = date.fromisoformat(args.session)
    out_dir = args.out or args.data_dir / "out" / f"f19-13-{date.today().isoformat()}"
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()

    # 1. mapa × XLSX -------------------------------------------------------
    rows = read_map()
    check(bool(rows), "mapa existe no lake", f"{len(rows)} linha(s)")
    if not rows:
        return 1
    source_sha = rows[0]["source_sha256"]
    raw_files = sorted((args.data_dir / "sector_map" / "raw").glob("classification-*.xlsx"))
    data: bytes | None = None
    raw_origin = None
    for path in reversed(raw_files):
        candidate = path.read_bytes()
        if hashlib.sha256(candidate).hexdigest().upper() == source_sha:
            data, raw_origin = candidate, str(path)
            break
    if data is None:
        with httpx.Client(
            headers={"User-Agent": UA, "Accept": "*/*"},
            timeout=httpx.Timeout(120.0, connect=30.0),
            follow_redirects=True,
        ) as client:
            response = client.get(URL)
            response.raise_for_status()
            data, raw_origin = response.content, "download"
    sha = hashlib.sha256(data).hexdigest().upper()
    check(
        sha == source_sha,
        "SHA-256 do XLSX == source_sha256 gravado",
        f"{sha} ({raw_origin})",
    )
    parsed = parse_xlsx_regex(data)
    xlsx_codes = parsed["codes"]
    counts = parsed["counts"]
    check(counts["codes"] == 353, "XLSX independente: 353 códigos", str(counts["codes"]))
    check(counts["sectors"] == 11, "XLSX independente: 11 setores", str(counts["sectors"]))
    check(
        not counts["bad_codes"]
        and not counts["duplicate_codes"]
        and not counts["incomplete_blocks"]
        and counts["empty_rows"] == 0
        and counts["unnamed_rows"] == 0,
        "XLSX independente: 0 inválido/duplicado/incompleto/vazio",
        json.dumps(
            {key: counts[key] for key in ("empty_rows", "unnamed_rows")}
            | {
                "bad": len(counts["bad_codes"]),
                "duplicates": len(counts["duplicate_codes"]),
                "incomplete": len(counts["incomplete_blocks"]),
            }
        ),
    )
    same = [row["code"] for row in rows if row["code"] in xlsx_codes]
    missing_map = sorted(set(xlsx_codes) - {row["code"] for row in rows})
    missing_xlsx = sorted({row["code"] for row in rows} - set(xlsx_codes))
    divergent = []
    for row in rows:
        other = xlsx_codes.get(row["code"])
        if other is None:
            continue
        if (
            row["setor"] != other["setor"]
            or (row["subsetor"] or "") != other["subsetor"]
            or (row["segmento"] or "") != other["segmento"]
            or row["emissor"] != other["emissor"]
            or (row["segmento_negociacao"] or "") != other["segmento_negociacao"]
        ):
            divergent.append(row["code"])
    check(
        len(same) == len(rows) == len(xlsx_codes) and not divergent,
        "mapa == XLSX linha a linha",
        f"{len(same)}/{len(rows)} iguais · só no mapa {missing_xlsx[:5]} · "
        f"só no XLSX {missing_map[:5]} · divergentes {divergent[:5]}",
    )
    snapshots = {row["snapshot_on"] for row in rows}
    check(
        len(snapshots) == 1 and None not in snapshots,
        "snapshot_on único no mapa",
        str(sorted(str(item) for item in snapshots)),
    )
    snapshot_on = next(iter(snapshots)) if len(snapshots) == 1 else None

    # 2. mediana do setor por fora ----------------------------------------
    model_version, ivs = session_ivs(session)
    check(model_version == 10, "model_version da sessão == 10", str(model_version))
    groups = medians_by_sector(xlsx_codes, ivs)
    medians = {
        sector: (statistics.median(values), len(values))
        for sector, values in groups.items()
    }
    mapped = [paper for paper in ivs if code_of(paper, set(xlsx_codes))]
    unmapped = sorted(paper for paper in ivs if not code_of(paper, set(xlsx_codes)))
    with_iv = sorted(paper for paper, value in ivs.items() if value is not None)
    solo = {
        "papers": len(ivs),
        "mapped": len(mapped),
        "unmapped": len(unmapped),
        "unmapped_list": unmapped,
        "papers_with_iv": len(with_iv),
        "sectors_with_ge_3": sum(1 for _median, n in medians.values() if n >= 3),
        "sector_sizes": {
            sector: n for sector, (_median, n) in sorted(medians.items())
        },
    }
    print(
        f"     cobertura: {solo['papers']} papéis · {solo['mapped']} mapeados · "
        f"{solo['papers_with_iv']} com IV · {solo['sectors_with_ge_3']} setores com n>=3"
    )

    api_contexts: dict[str, Any] = {}
    for paper in CONTROLS:
        body = api_get(f"/api/t/{paper}/context?sections=relative&date={session.isoformat()}")
        api_contexts[paper] = body["data"].get("relative")
    api_check_rows = []
    for paper in CONTROLS:
        relative = api_contexts.get(paper) or {}
        code = code_of(paper, set(xlsx_codes))
        sector = xlsx_codes[code]["setor"] if code else None
        median, n = medians.get(sector, (None, 0)) if sector else (None, 0)
        iv = ivs.get(paper)
        expected = (
            float(iv) - median
            if iv is not None and median is not None and n >= 3
            else None
        )
        published = relative.get("iv_rel_sector_pts")
        flags = list(relative.get("flags") or [])
        api_check_rows.append(
            {
                "paper": paper,
                "code": code,
                "sector": sector,
                "n_sector_with_iv": n,
                "median": median,
                "iv_atm_30d": iv,
                "expected_iv_rel_sector_pts": expected,
                "published_iv_rel_sector_pts": published,
                "diff": (
                    None
                    if expected is None or published is None
                    else abs(float(published) - expected)
                ),
                "sector_snapshot_on": relative.get("sector_snapshot_on"),
                "flags": flags,
                "has_key": "sector_snapshot_on" in relative,
            }
        )

    for paper in CONTROLS:
        row = next(item for item in api_check_rows if item["paper"] == paper)
        expected = row["expected_iv_rel_sector_pts"]
        published = row["published_iv_rel_sector_pts"]
        if expected is None:
            check(
                published is None,
                f"{paper}: sem valor esperado (n<3 ou sem IV) e API null",
                f"flags {row['flags']}",
            )
        else:
            check(
                published is not None and abs(float(published) - expected) <= TOL,
                f"{paper}: API == mediana recalculada",
                f"esperado {expected!r} · publicado {published!r} · Δ {row['diff']}",
            )
        check(
            row["has_key"] and row["sector_snapshot_on"] == snapshot_on,
            f"{paper}: sector_snapshot_on == mapa",
            f"{row['sector_snapshot_on']!r} × {snapshot_on!r}",
        )

    for paper, expected_value in EXPECTED_VALUE.items():
        row = next(item for item in api_check_rows if item["paper"] == paper)
        published = row["published_iv_rel_sector_pts"]
        ok = published is not None and abs(float(published) - expected_value) <= TOL
        check(
            ok,
            f"{paper}: número ratificado na aceitação ({expected_value})",
            f"publicado {published!r}",
        )

    for paper, flag in EXPECTED_FLAG.items():
        row = next(item for item in api_check_rows if item["paper"] == paper)
        flags = row["flags"]
        ok = flag in flags
        if flag == "sector_unmapped":
            ok = ok and "sector_too_small" not in flags
        check(ok, f"{paper}: flag {flag}", json.dumps(flags))

    # 3. sector_snapshot_on na página do screen ---------------------------
    screen = api_get(
        f"/api/screen?date={session.isoformat()}&include=relative&max_rows=60&offset=0"
    )
    screen_rows = screen["data"]["rows"]
    with_relative = [row for row in screen_rows if "relative" in row]
    without = [row.get("underlying") for row in screen_rows if "relative" not in row]
    keys_ok = all("sector_snapshot_on" in row["relative"] for row in with_relative)
    values_ok = all(
        row["relative"].get("sector_snapshot_on") in (None, snapshot_on)
        for row in with_relative
    )
    check(
        len(with_relative) == len(screen_rows) and keys_ok and values_ok,
        "screen?include=relative: sector_snapshot_on em 100% das linhas",
        f"{len(with_relative)}/{len(screen_rows)} · sem bloco {without[:5]}",
    )
    iso_ok = all(
        row["relative"].get("sector_snapshot_on") is None
        or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(row["relative"]["sector_snapshot_on"]))
        for row in with_relative
    )
    check(iso_ok, "sector_snapshot_on em ISO (ou null)", "regex AAAA-MM-DD")
    screen_unmapped = sorted(
        row["underlying"]
        for row in with_relative
        if "sector_unmapped" in (row["relative"].get("flags") or [])
    )
    print(f"     screen: {len(screen_unmapped)} papel(is) sector_unmapped na página")
    print(f"     screen: papéis com IV relativa na página = {len(with_relative)}")

    proof = {
        "session": session.isoformat(),
        "date": date.today().isoformat(),
        "http": args.http,
        "model_version": model_version,
        "snapshot_on": snapshot_on,
        "source_sha256": sha,
        "raw_origin": raw_origin,
        "map_rows": len(rows),
        "xlsx": {
            "counts": {
                key: (len(value) if isinstance(value, list) else value)
                for key, value in counts.items()
            },
            "sectors": sorted({item["setor"] for item in xlsx_codes.values()}),
        },
        "coverage": solo,
        "controls": api_check_rows,
        "screen_page": {
            "rows": len(screen_rows),
            "with_relative": len(with_relative),
            "unmapped": screen_unmapped,
        },
        "checks": [
            {"ok": ok, "label": label, "detail": detail} for ok, label, detail in RESULTS
        ],
        "seconds": round(time.perf_counter() - started, 3),
    }
    (out_dir / "proof.json").write_text(
        json.dumps(proof, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    (out_dir / "xlsx_check.json").write_text(
        json.dumps(
            {
                "source_sha256": sha,
                "raw_origin": raw_origin,
                "counts": proof["xlsx"]["counts"],
                "divergent": divergent,
                "only_in_map": missing_xlsx,
                "only_in_xlsx": missing_map,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (out_dir / "api_check.json").write_text(
        json.dumps(
            {"controls": api_check_rows, "screen_page": proof["screen_page"]},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )

    failed = [label for ok, label, _detail in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS · {proof['seconds']}s")
    print(f"prova: {out_dir / 'proof.json'}")
    if failed:
        print("FAIL: " + "; ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
