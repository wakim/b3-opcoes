"""F15.0 — sondagem das fontes externas do contexto do papel (nada é gravado no lake).

Roda no serviço `test` (tem `b3o`, `httpx`, `duckdb`):

    podman compose run --rm test python scripts/probe_sources.py

Saídas: `data/out/f15ctx-fontes-AAAA-MM-DD.json` e os primeiros 200 KB de cada
resposta em `data/out/f15ctx-fontes-AAAA-MM-DD/`. Nenhuma conclusão sem bruto:
todo `status`/`notes` aponta para um arquivo de evidência.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import httpx

from b3o.ingest.fetch import BROWSER_UA
from b3o.query.service import QueryService, load_prepare_state

RAW_LIMIT = 200_000
UA = BROWSER_UA

SGS_PTAX = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados"
B3_LISTED = (
    "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/"
    "CompanyCall/GetListedSupplementCompany/{payload}"
)
BDI_EXPORT = "https://arquivos.b3.com.br/bdi/table/export/csv"
CVM_CAD = "https://dados.cvm.gov.br/dados/CIA_ABERTA/CAD/DADOS/cad_cia_aberta.csv"
ISSUERS = ("VALE", "PETR", "ITUB", "BBAS", "TAEE", "KLBN", "SBSP")

MACRO_URLS = {
    "copom": "https://www.bcb.gov.br/estabilidadefinanceira/copom",
    "fomc": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
    "ipca": "https://www.ibge.gov.br/estatisticas/economicas/precos-e-custos/9256-indice-nacional-de-precos-ao-consumidor-amplo.html",
    "payroll": "https://www.bls.gov/schedule/news_release/emp_sit.htm",
}


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(120.0, connect=30.0, read=120.0),
        headers={"User-Agent": UA, "Accept": "*/*"},
        follow_redirects=True,
    )


def _save_raw(out: Path, name: str, payload: bytes | str) -> str:
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    path = out / name
    path.write_bytes(data[:RAW_LIMIT])
    return f"{out.name}/{name}"


def _probe_ptax(client: httpx.Client, out: Path, today: str) -> dict[str, object]:
    result: dict[str, object] = {
        "status": "fail",
        "evidence": [],
        "columns": [],
        "history_window": {},
        "notes": [],
    }
    queries = {
        "novembro_2026": {
            "formato": "json",
            "dataInicial": "01/11/2026",
            "dataFinal": "30/11/2026",
        },
        "sem_datas": {"formato": "json"},
        "mais_de_10_anos": {
            "formato": "json",
            "dataInicial": "01/01/2010",
            "dataFinal": "30/11/2026",
        },
    }
    points: list[dict[str, object]] = []
    for name, params in queries.items():
        try:
            response = client.get(SGS_PTAX, params=params)
        except httpx.HTTPError as exc:
            result["notes"].append(f"{name}: falha de rede {type(exc).__name__}: {exc}")
            continue
        evidence = _save_raw(out, f"ptax-{name}.json", response.content)
        result["evidence"].append(evidence)
        result.setdefault("http", {})[name] = response.status_code
        if response.status_code != 200:
            result["notes"].append(f"{name}: HTTP {response.status_code}; bruto em {evidence}")
            continue
        try:
            payload = response.json()
        except ValueError as exc:
            result["notes"].append(f"{name}: corpo não é JSON ({exc}); bruto em {evidence}")
            continue
        if name == "novembro_2026" and isinstance(payload, list):
            points = payload
            result["columns"] = sorted({k for row in payload if isinstance(row, dict) for k in row})
            result["history_window"] = {
                "first": payload[0] if payload else None,
                "last": payload[-1] if payload else None,
                "n": len(payload),
            }
        else:
            result.setdefault("limits", {})[name] = {
                "n": len(payload) if isinstance(payload, list) else None,
                "type": type(payload).__name__,
                "head": str(payload)[:500],
            }
    if points:
        # Um número conferido à mão: o último ponto de novembro, com o bruto ao lado.
        sample = next((p for p in reversed(points) if p.get("data") == "30/11/2026"), points[-1])
        result["hand_check"] = {
            "value": sample,
            "source": "SGS 1 (PTAX venda, R$/US$) — bruto em ptax-novembro_2026.json",
            "bulletin": "https://www.bcb.gov.br/estabilidadefinanceira/boletimptax",
        }
        result["status"] = "ok"
    return result


def _probe_b3(client: httpx.Client, out: Path, service: QueryService) -> dict[str, object]:
    result: dict[str, object] = {
        "status": "fail",
        "evidence": [],
        "columns": [],
        "history_window": {},
        "notes": [],
        "issuers": {},
    }
    for issuer in ISSUERS:
        payload = base64.b64encode(
            json.dumps(
                {"issuingCompany": issuer, "language": "pt-br"},
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).decode("ascii")
        url = B3_LISTED.format(payload=payload)
        try:
            response = client.get(url)
        except httpx.HTTPError as exc:
            result["notes"].append(f"{issuer}: rede {type(exc).__name__}: {exc}")
            time.sleep(1.0)
            continue
        evidence = _save_raw(out, f"b3-listed-{issuer}.txt", response.content)
        result["evidence"].append(evidence)
        item: dict[str, object] = {
            "status": response.status_code,
            "bytes": len(response.content),
            "evidence": evidence,
        }
        if response.status_code != 200:
            result["notes"].append(f"{issuer}: HTTP {response.status_code}; bruto em {evidence}")
            result["issuers"][issuer] = item
            time.sleep(1.0)
            continue
        raw = response.content
        decoded: object = None
        fmt = "desconhecido"
        for enc in ("utf-8", "utf-8-sig", "latin-1"):
            try:
                text = raw.decode(enc)
            except UnicodeDecodeError:
                continue
            try:
                decoded = json.loads(text)
                fmt = "json"
                break
            except ValueError:
                try:
                    decoded = json.loads(base64.b64decode(b"".join(text.split()), validate=True))
                    fmt = "base64-json"
                    break
                except Exception:  # noqa: BLE001 - tentativa seguinte
                    pass
        item["format"] = fmt
        root = decoded
        if isinstance(decoded, list) and decoded and isinstance(decoded[0], dict):
            root = decoded[0]
            item["root_type"] = "list[dict]"
        if isinstance(root, dict):
            keys = sorted(root.keys())
            item["keys"] = keys
            result["columns"] = sorted(set(result["columns"]) | set(keys))
            for key, value in root.items():
                if isinstance(value, list):
                    result.setdefault("list_columns", {})[key] = sorted(
                        {k for row in value if isinstance(row, dict) for k in row}
                    )
                    labels = sorted(
                        {
                            str(row.get("label"))
                            for row in value
                            if isinstance(row, dict) and row.get("label") is not None
                        }
                    )
                    if labels:
                        result.setdefault("labels", {}).setdefault(key, []).extend(
                            lab for lab in labels if lab not in result["labels"].get(key, [])
                        )
            labels_all = [
                str(row.get("label"))
                for value in root.values()
                if isinstance(value, list)
                for row in value
                if isinstance(row, dict) and row.get("label") is not None
            ]
            item["labels"] = sorted(set(labels_all))
            years = sorted(
                {
                    str(row.get("lastDatePrior"))[-4:]
                    for value in root.values()
                    if isinstance(value, list)
                    for row in value
                    if isinstance(row, dict) and row.get("lastDatePrior")
                }
            )
            item["years"] = years
            result["history_window"].setdefault(issuer, {"years": years})
            item["total_number_shares"] = root.get("totalNumberShares")
            item["stock_dividend_factors"] = [
                {
                    "label": row.get("label"),
                    "factor": row.get("factor"),
                    "lastDatePrior": row.get("lastDatePrior"),
                    "isinCode": row.get("isinCode"),
                }
                for row in root.get("stockDividends", [])
                if isinstance(row, dict)
            ]
            item["cash_dividends_last"] = [
                {
                    "label": row.get("label"),
                    "rate": row.get("rate"),
                    "approvedOn": row.get("approvedOn"),
                    "lastDatePrior": row.get("lastDatePrior"),
                    "isinCode": row.get("isinCode"),
                }
                for row in root.get("cashDividends", [])[:6]
                if isinstance(row, dict)
            ]
        else:
            item["decoded_type"] = type(decoded).__name__
        result["issuers"][issuer] = item
        time.sleep(1.0)  # 1 s entre chamadas; registrar 403/429 (WAF)

    # Comparação com o B2: 2 últimos proventos em dinheiro de VALE3.
    try:
        isin = _isin_of("VALE3", service)
        events = [
            {"date": e.date.isoformat(), "delta_strike": e.delta_strike, "kind": e.kind}
            for e in service.strike_events(years=[2025, 2026])
            if e.underlying in {"VALE3", isin} and e.kind == "dividend"
        ][-4:]
    except Exception as exc:  # noqa: BLE001
        isin = None
        events = []
        result["notes"].append(f"strike_events VALE3 indisponível: {type(exc).__name__}: {exc}")
    result["vale3_crosscheck"] = {
        "isin": isin,
        "strike_events_last2_dividend": events,
        "note": "delta_strike é MAGNITUDE em centavos; valor bruto/line: /100",
    }
    result["status"] = "ok" if any(
        isinstance(v, dict) and v.get("status") == 200 for v in result["issuers"].values()
    ) else "fail"
    return result


def _isin_of(ticker: str, service: QueryService) -> str | None:
    paths = sorted(
        (service.data_dir / "raw_cotahist").glob("year=*/part-0.parquet")
    )
    if not paths:
        return None
    con = duckdb.connect()
    try:
        rows = con.execute(
            "SELECT DISTINCT isin_underlying FROM read_parquet(?) "
            "WHERE ticker = ? AND tpmerc = '010' LIMIT 1",
            [list(map(str, paths)), ticker],
        ).fetchall()
    finally:
        con.close()
    return str(rows[0][0]) if rows else None


def _probe_lending(client: httpx.Client, out: Path, service: QueryService) -> dict[str, object]:
    result: dict[str, object] = {
        "status": "fail",
        "evidence": [],
        "columns": [],
        "history_window": {},
        "notes": [],
    }
    capture_path = out / "bdi-capture.json"
    names: list[str] = []
    if capture_path.is_file():
        capture = json.loads(capture_path.read_text(encoding="utf-8"))
        names = sorted(
            {
                str(item.get("post_data", {}).get("Name"))
                for item in capture.get("captured", [])
                if isinstance(item.get("post_data"), dict) and item["post_data"].get("Name")
            }
        )
    if not names:
        # Nomes lidos em `/bdi/table/classifications` (01/12/2026): o nó
        # "Empréstimos de ativos" declara BTBLendingOpenPosition e BTBLoanBalance.
        names = ["BTBLendingOpenPosition", "BTBLoanBalance"]
        result["notes"].append(
            "Name não veio da captura; usando os nomes declarados em "
            "`/bdi/table/classifications` (BTBLendingOpenPosition, BTBLoanBalance)"
        )
    result["captured_names"] = names
    calendar = service.lake_calendar()
    if not calendar:
        result["notes"].append("lake sem calendário")
        return result
    dates = [calendar[-1], calendar[-21], calendar[-61]]
    for name in names:
        for when in dates:
            body = {
                "Name": name,
                "Date": when.isoformat(),
                "FinalDate": when.isoformat(),
                "ClientId": "",
                "Filters": None,
            }
            try:
                response = client.post(
                    BDI_EXPORT,
                    json=body,
                    headers={"User-Agent": UA, "Accept": "text/csv, */*"},
                )
            except httpx.HTTPError as exc:
                result["notes"].append(f"{name}/{when}: rede {type(exc).__name__}: {exc}")
                continue
            slug = f"bdi-{name.lower()}-{when.isoformat()}.txt"
            evidence = _save_raw(out, slug, response.content)
            result["evidence"].append(evidence)
            text = ""
            for enc in ("utf-8-sig", "latin-1"):
                try:
                    text = response.content.decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            lines = [line for line in text.splitlines() if line.strip()]
            # O preâmbulo varia e a linha do glossário também tem ";": o header
            # certo é o que começa pela coluna de data/código (AGENTS).
            header = next(
                (
                    line
                    for line in lines
                    if line.lower().startswith(("data;", "instrumento"))
                    or "código if" in line.lower()
                ),
                lines[0] if lines else "",
            )
            columns = [c.strip() for c in header.split(";")]
            rate_header = next((line for line in lines[:6] if "taxa" in line.lower()), "")
            item = {
                "name": name,
                "date": when.isoformat(),
                "status": response.status_code,
                "bytes": len(response.content),
                "lines": len(lines),
                "encoding": "utf-8-sig"
                if response.content.startswith(b"\xef\xbb\xbf")
                else "latin-1/utf-8",
                "header": header[:2000],
                "columns": columns,
                "has_rate": bool(rate_header),
                "rate_header": rate_header[:500],
                "no_data_marker": any("nenhum resultado" in line.lower() for line in lines[:20]),
                "evidence": evidence,
            }
            result.setdefault("probes", []).append(item)
            if header:
                result["columns"] = sorted(
                    set(result["columns"]) | {c.strip() for c in header.split(";")}
                )
    if result.get("probes"):
        result["status"] = "ok"
    return result


def _probe_cvm_sector(client: httpx.Client, out: Path) -> dict[str, object]:
    result: dict[str, object] = {
        "status": "fail",
        "evidence": [],
        "columns": [],
        "history_window": {},
        "notes": ["opcional: não entra na F15 sem decisão do dono"],
    }
    try:
        response = client.get(CVM_CAD)
    except httpx.HTTPError as exc:
        result["notes"].append(f"rede {type(exc).__name__}: {exc}")
        return result
    evidence = _save_raw(out, "cvm-cad-header.txt", response.content[:20_000])
    result["evidence"].append(evidence)
    result["http"] = response.status_code
    if response.status_code != 200:
        result["notes"].append(f"HTTP {response.status_code}")
        return result
    text = response.content[:20_000].decode("latin-1")
    result["columns"] = text.splitlines()[0].split(";") if text else []
    result["has_sector"] = any("SETOR" in c.upper() for c in result["columns"])
    result["status"] = "ok"
    return result


def _probe_macro(client: httpx.Client, out: Path) -> dict[str, object]:
    result: dict[str, object] = {
        "status": "partial",
        "evidence": [],
        "columns": [],
        "history_window": {},
        "notes": [],
        "urls": MACRO_URLS,
    }
    for kind, url in MACRO_URLS.items():
        try:
            response = client.get(url)
        except httpx.HTTPError as exc:
            result["notes"].append(f"{kind}: rede {type(exc).__name__}: {exc}")
            continue
        evidence = _save_raw(out, f"macro-{kind}.html", response.content)
        result["evidence"].append(evidence)
        result.setdefault("http", {})[kind] = response.status_code
        result.setdefault("bytes", {})[kind] = len(response.content)
    result["notes"].append(
        "datas concretas para o YAML dependem da leitura das páginas oficiais; "
        "até que data cada tipo está publicado é registrado no relatório, não inferido da URL"
    )
    return result


def main() -> int:
    today = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
    out = Path("/data/out") / f"f15ctx-fontes-{today}"
    out.mkdir(parents=True, exist_ok=True)
    data_dir = Path("/data")
    service = QueryService(data_dir)
    state = load_prepare_state(data_dir)
    sources: dict[str, object] = {}
    with _client() as client:
        sources["ptax_sgs_1"] = _probe_ptax(client, out, today)
        sources["b3_listed_supplement"] = _probe_b3(client, out, service)
        sources["bdi_lending"] = _probe_lending(client, out, service)
        sources["cvm_sector_optional"] = _probe_cvm_sector(client, out)
        sources["macro_calendar"] = _probe_macro(client, out)

    report = {
        "phase": "F15.0",
        "date": today,
        "data_dir": str(data_dir),
        "universe_count": len(state.universe),
        "universe_session": state.universe_session.isoformat() if state.universe_session else None,
        "sources": sources,
    }
    path = Path("/data/out") / f"f15ctx-fontes-{today}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        name: {"status": value.get("status"), "evidence": len(value.get("evidence", []))}
        for name, value in sources.items()
    }
    print(json.dumps({"report": str(path), "sources": summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
