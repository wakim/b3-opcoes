"""Prova aditiva das respostas (E2): só chaves novas onde foram pedidas.

Não importa `b3o`. Compara os JSONs capturados antes/depois da integração e
confirma que:

- `screen`, `health` e `context` (sem seção nova) são byte a byte iguais;
- `chain`, `series` e `liquid` diferem **apenas** por `liquidity_tier` e
  `liquidity_tier_flags`: removendo essas duas chaves, o JSON é idêntico;
- o baseline do Pacote A para `chain` também fecha após remover as chaves.

Evidência: `/data/out/f19-e2-2026-12-03/byte_proof.json`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT = Path("/data/out/f19-e2-2026-12-03")
BEFORE = OUT / "baseline"
AFTER = OUT / "after"
PACKAGE_A = Path("/data/out/f19-a-2026-12-03/after-final")
NEW_KEYS = ("liquidity_tier", "liquidity_tier_flags")
CHECKS: list[dict[str, Any]] = []


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: strip(item) for key, item in value.items() if key not in NEW_KEYS}
    if isinstance(value, list):
        return [strip(item) for item in value]
    return value


def new_keys(value: Any, found: set[str] | None = None) -> set[str]:
    found = found if found is not None else set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in NEW_KEYS:
                found.add(key)
            new_keys(item, found)
    elif isinstance(value, list):
        for item in value:
            new_keys(item, found)
    return found


def check(ok: bool, label: str, detail: str = "") -> None:
    CHECKS.append({"pass": ok, "label": label, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def canonical(value: dict[str, Any]) -> str:
    """Compara o conteúdo, fora carimbos de parede/estado externo volátil.

    `data.as_of` é carimbo de parede; `data.oi_bdi_status` é o **estado externo**
    do BDI no momento da chamada (passou de erro de formato para `Publishing`
    entre as duas capturas, sem mudança de código). Nenhum dos dois é um número
    derivado do lake, e os dois são excluídos explicitamente.
    """
    copy = json.loads(json.dumps(value, ensure_ascii=False))
    if "data" in copy and isinstance(copy["data"], dict):
        copy["data"].pop("as_of", None)
        copy["data"].pop("oi_bdi_status", None)
    return json.dumps(copy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def main() -> None:
    for name in ("screen-plain", "screen-skew", "context-default", "context-hp", "health"):
        before, after = load(BEFORE / f"{name}.json"), load(AFTER / f"{name}.json")
        check(
            canonical(before) == canonical(after),
            f"{name}: idêntico sem parâmetro novo",
            f"{len(json.dumps(before))} → {len(json.dumps(after))} chars",
        )

    for name in ("series-petra456", "series-valel1", "liquid20"):
        before, after = load(BEFORE / f"{name}.json"), load(AFTER / f"{name}.json")
        check(
            strip(before) == strip(after),
            f"{name}: idêntico removendo só as chaves novas",
            f"chaves novas={sorted(new_keys(after))}",
        )
        check(
            new_keys(after) <= set(NEW_KEYS) and bool(new_keys(after)),
            f"{name}: só chaves de tier adicionadas",
        )

    for name in ("chain-default", "chain-all"):
        before, after = load(PACKAGE_A / f"{name}.json"), load(AFTER / f"{name}.json")
        check(
            strip(before) == strip(after),
            f"{name} (baseline Pacote A): idêntico removendo só as chaves novas",
            f"chaves novas={sorted(new_keys(after))}",
        )

    report = {
        "checks": CHECKS,
        "pass": all(item["pass"] for item in CHECKS),
    }
    (OUT / "byte_proof.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"RESULT={'PASS' if report['pass'] else 'FAIL'} — {len(CHECKS)} critérios")


if __name__ == "__main__":
    main()
