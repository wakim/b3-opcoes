"""Configuração do pipeline (`config.yaml` plano — P-B, contrato Onda C §2).

Quatro chaves, nomes iguais aos campos de `Config`: `data_dir`, `log_level`,
`model_version`, `cotahist_base_url`. Segredo nunca mora aqui (`APP_TOKEN` vai no
`.env`); o YAML é versionado e legível por humano.

Regras:

- **falha explícita**: arquivo ausente, YAML torto, chave faltando, chave
  desconhecida, tipo errado ou valor fora do domínio viram
  `SourceFailure(code="bad_config")` com dica acionável. Nunca `KeyError` cru,
  nunca default silencioso (uma `data_dir` default escreveria o lake no lugar
  errado — o pior tipo de bug);
- chave desconhecida é erro de propósito: protege contra typo
  (`data_dirr`) que cairia em default e apontaria o lake para outro lugar;
- `B3_DATA_DIR` (documentada no `PLAN.md` como raiz do lake no container)
  sobrepõe `data_dir` quando definida e não vazia — é o mesmo `/data` do
  compose, e é o único override por ambiente;
- a URL do COTAHIST ganha a barra final se faltar (`base + "COTAHIST_A…"`).

Sem relógio, sem rede, sem I/O além de ler o arquivo (o teste de arquitetura
proíbe leitura de relógio em `src/`, P-C).
"""

from __future__ import annotations

import datetime as dt
import math
import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx
import yaml

from b3o.derive.cost import COST_KINDS, CostConfig, FeeRates
from b3o.ingest.errors import SourceError, SourceFailure

CONFIG_KEYS = ("data_dir", "log_level", "model_version", "cotahist_base_url", "costs")
"""Chaves aceitas no YAML (a ordem é a do `config.yaml` versionado)."""

REQUIRED_KEYS = ("data_dir", "log_level", "model_version", "cotahist_base_url")
"""Chaves obrigatórias: `costs` é opcional e, sem ela, o custo é `null` + flag."""

COST_KEYS = (*COST_KINDS, "corretagem", "slippage")
"""Blocos aceitos em `costs:` (`option`, `stock`, `corretagem`, `slippage`)."""

COST_RATE_KEYS = ("source", "as_of", "negociacao_pct", "liquidacao_pct", "registro_pct")
COST_CORRETAGEM_KEYS = ("source", "as_of", "brl_por_contrato")
COST_SLIPPAGE_KEYS = ("source", "as_of", "fit_pct", "excess_pct")

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

DATA_DIR_ENV = "B3_DATA_DIR"
"""Override de `data_dir` por ambiente (o `/data` do compose/PLAN.md)."""

_HINT_CONFIG = (
    "confira config.yaml na raiz: data_dir, log_level, model_version e "
    "cotahist_base_url, valores planos (P-B). Nenhum segredo mora aqui"
)

_HINT_COSTS = (
    "costs é opcional e vive num bloco próprio: option/stock com source, as_of e as "
    "alíquotas em %, corretagem em R$ por contrato (100 ações) e slippage em % do "
    "financeiro. Sem ele o custo sai null + cost_not_configured — nunca zero"
)


@dataclass(frozen=True, slots=True)
class Config:
    """Configuração validada do pipeline (imutável, sem default silencioso)."""

    data_dir: Path
    """Raiz do lake (`/data` no container, bind de `./data`)."""

    log_level: str
    """Nível do `logging` padrão, maiúsculo (P-F)."""

    model_version: int
    """Versão do cálculo derivado; sobe a cada mudança de fórmula (≥ 1)."""

    cotahist_base_url: str
    """Base do COTAHIST viva (`…/InstDados/SerHist/`), com barra final."""

    costs: CostConfig = CostConfig()
    """Tabela de custo de execução (Fase C); vazia = custo `null` + flag."""


def load_config(path: Path) -> Config:
    """Lê e valida o YAML plano; qualquer problema vira `bad_config` com dica."""
    source = Path(path)
    raw = _read_yaml(source)
    if raw is None:
        raise _failure(f"{source}: YAML vazio", _HINT_CONFIG)
    if not isinstance(raw, dict):
        raise _failure(
            f"{source}: esperado objeto plano de chaves, veio {type(raw).__name__}",
            _HINT_CONFIG,
        )

    unknown = sorted(set(raw) - set(CONFIG_KEYS))
    if unknown:
        raise _failure(
            f"{source}: chave(s) desconhecida(s): {unknown}",
            f"as chaves válidas são {list(CONFIG_KEYS)}; typo em chave vira erro, "
            "nunca default silencioso",
        )
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    if missing:
        raise _failure(
            f"{source}: chave(s) faltando: {missing}",
            "declare todas as chaves de config.yaml (nenhuma tem default); veja o "
            "arquivo versionado na raiz",
        )

    data_dir = _data_dir(raw["data_dir"], source)
    log_level = _log_level(raw["log_level"], source)
    model_version = _model_version(raw["model_version"], source)
    base_url = _base_url(raw["cotahist_base_url"], source)
    costs = parse_cost_config(raw.get("costs"), source)

    return Config(
        data_dir=data_dir,
        log_level=log_level,
        model_version=model_version,
        cotahist_base_url=base_url,
        costs=costs,
    )


def _data_dir(value: object, source: Path) -> Path:
    """`data_dir` → `Path` absoluto ou relativo; ambiente sobrepõe se definido."""
    if not isinstance(value, str) or not value.strip():
        raise _failure(
            f"{source}: data_dir inválido ({value!r}), esperado caminho não vazio",
            "no container é /data (bind de ./data); no host, o caminho que o prepare "
            "deve usar",
        )
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    return Path(override or value.strip())


def _log_level(value: object, source: Path) -> str:
    if not isinstance(value, str) or value.strip().upper() not in LOG_LEVELS:
        raise _failure(
            f"{source}: log_level inválido ({value!r}), esperado um de {list(LOG_LEVELS)}",
            "log_level é o nível do logging padrão (P-F), em maiúsculas",
        )
    return value.strip().upper()


def _model_version(value: object, source: Path) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _failure(
            f"{source}: model_version inválido ({value!r}), esperado inteiro ≥ 1",
            "model_version começa em 1 e sobe a cada mudança de fórmula (AGENTS.md)",
        )
    return value


def _base_url(value: object, source: Path) -> str:
    """URL base do COTAHIST: http(s) absoluta, com barra final normalizada."""
    if not isinstance(value, str) or not value.strip():
        raise _failure(
            f"{source}: cotahist_base_url inválido ({value!r}), esperado URL https",
            "a URL viva é https://bvmf.bmfbovespa.com.br/InstDados/SerHist/ (a antiga "
            "arquivos.b3.com.br/dados/pregao/cotahist está morta — AGENTS.md)",
        )
    base = value.strip()
    if not base.endswith("/"):
        base += "/"
    try:
        parsed = httpx.URL(base)
    except (httpx.InvalidURL, ValueError) as exc:
        raise _failure(
            f"{source}: cotahist_base_url não é URL válida: {value!r}",
            "use https://bvmf.bmfbovespa.com.br/InstDados/SerHist/",
        ) from exc
    if parsed.scheme not in {"http", "https"} or not parsed.host:
        raise _failure(
            f"{source}: cotahist_base_url sem esquema http(s) ou host: {value!r}",
            "use https://bvmf.bmfbovespa.com.br/InstDados/SerHist/",
        )
    return base


def _read_yaml(source: Path) -> object:
    """Lê o arquivo e devolve o YAML cru; ausência/erro de leitura/YAML torto é `bad_config`."""
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise _failure(
            f"config não encontrado: {source}",
            "crie config.yaml na raiz (ou passe --config com o caminho certo); "
            "no container ele está em /app/config.yaml",
        ) from exc
    except OSError as exc:
        raise _failure(
            f"não foi possível ler {source}: {exc}",
            "confira permissão/caminho do config (no bind do Windows: modo 666 é normal)",
        ) from exc
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise _failure(f"{source}: YAML inválido: {exc}", _HINT_CONFIG) from exc


def load_cost_config(path: Path) -> CostConfig:
    """Lê **só** o bloco `costs:` do `config.yaml` (leitura do `structure_eval`).

    Mesma validação do `load_config`, sem exigir as chaves do pipeline: é o caminho
    de quem roda dentro da API e quer a tabela de custo sem carregar o config
    inteiro. Arquivo ausente, ilegível, YAML torto ou bloco inválido viram
    `SourceFailure(code="bad_config")` — quem chama decide entre propagar (CLI) e
    degradar para custo `null` + flag (API/MCP, contrato da Fase C).
    """
    raw = _read_yaml(Path(path))
    if not isinstance(raw, dict):
        raise _failure(
            f"{path}: esperado objeto plano de chaves, veio {type(raw).__name__}",
            _HINT_CONFIG,
        )
    return parse_cost_config(raw.get("costs"), Path(path))


def parse_cost_config(value: object, source: Path) -> CostConfig:
    """Bloco `costs:` → `CostConfig` (tipos, não-negatividade e procedência).

    Ausente/`null` é o estado **legítimo** de "não configurado": devolve a config
    vazia e o cálculo de custo sai `None` + `cost_not_configured`. Bloco presente
    com tipo errado, chave desconhecida, número negativo ou tarifa > 100% é
    `bad_config` — tarifa torta não vira custo torto.
    """
    if value is None:
        return CostConfig()
    if not isinstance(value, dict):
        raise _failure(
            f"{source}: costs inválido ({type(value).__name__}), esperado objeto com "
            f"{list(COST_KEYS)}",
            _HINT_COSTS,
        )
    unknown = sorted(set(value) - set(COST_KEYS))
    if unknown:
        raise _failure(
            f"{source}: costs tem chave(s) desconhecida(s): {unknown}",
            f"os blocos aceitos são {list(COST_KEYS)}; typo em chave vira erro",
        )

    corretagem = _cost_block(value.get("corretagem"), "corretagem", COST_CORRETAGEM_KEYS, source)
    slippage = _cost_block(value.get("slippage"), "slippage", COST_SLIPPAGE_KEYS, source)
    fit = _percent(
        slippage.get("fit_pct") if slippage else None, "costs.slippage.fit_pct", source
    )
    excess = _percent(
        slippage.get("excess_pct") if slippage else None, "costs.slippage.excess_pct", source
    )
    if fit is not None and excess is not None and excess < fit:
        raise _failure(
            f"{source}: costs.slippage.excess_pct ({excess}) < fit_pct ({fit})",
            "o proxy de slippage só faz sentido se a fração de quem não cabe no "
            "volume for maior ou igual à de quem cabe",
        )

    return CostConfig(
        option=_fee_rates(value.get("option"), "option", source),
        stock=_fee_rates(value.get("stock"), "stock", source),
        corretagem_brl_por_contrato=_money(
            corretagem.get("brl_por_contrato") if corretagem else None,
            "costs.corretagem.brl_por_contrato",
            source,
        ),
        corretagem_source=_cost_text(
            corretagem.get("source") if corretagem else None, "costs.corretagem.source", source
        ),
        corretagem_as_of=_cost_date(
            corretagem.get("as_of") if corretagem else None, "costs.corretagem.as_of", source
        ),
        slippage_fit_pct=fit,
        slippage_excess_pct=excess,
        slippage_source=_cost_text(
            slippage.get("source") if slippage else None, "costs.slippage.source", source
        ),
        slippage_as_of=_cost_date(
            slippage.get("as_of") if slippage else None, "costs.slippage.as_of", source
        ),
    )


def _cost_block(value: object, name: str, keys: tuple[str, ...], source: Path) -> dict | None:
    """Um bloco de `costs:`: objeto com chaves conhecidas, ou `None` se ausente."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _failure(
            f"{source}: costs.{name} inválido ({type(value).__name__}), esperado objeto "
            f"com {list(keys)}",
            _HINT_COSTS,
        )
    unknown = sorted(set(value) - set(keys))
    if unknown:
        raise _failure(
            f"{source}: costs.{name} tem chave(s) desconhecida(s): {unknown}",
            f"as chaves de costs.{name} são {list(keys)}; typo em chave vira erro",
        )
    return value


def _fee_rates(value: object, kind: str, source: Path) -> FeeRates:
    """Bloco `costs.<classe>` → `FeeRates` (alíquotas em % + fonte + `as_of`)."""
    block = _cost_block(value, kind, COST_RATE_KEYS, source)
    if block is None:
        return FeeRates()
    return FeeRates(
        negociacao_pct=_percent(
            block.get("negociacao_pct"), f"costs.{kind}.negociacao_pct", source
        ),
        liquidacao_pct=_percent(
            block.get("liquidacao_pct"), f"costs.{kind}.liquidacao_pct", source
        ),
        registro_pct=_percent(block.get("registro_pct"), f"costs.{kind}.registro_pct", source),
        source=_cost_text(block.get("source"), f"costs.{kind}.source", source),
        as_of=_cost_date(block.get("as_of"), f"costs.{kind}.as_of", source),
    )


def _percent(value: object, path: str, source: Path) -> float | None:
    """Alíquota em **%** do financeiro: número finito em `[0, 100]`, ou ausente."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _failure(
            f"{source}: {path} inválido ({value!r}), esperado número em % (0,037 = 0,037%)",
            _HINT_COSTS,
        )
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 100.0:
        raise _failure(
            f"{source}: {path} fora do domínio ({value!r}), esperado 0 ≤ x ≤ 100 (%)",
            _HINT_COSTS,
        )
    return number


def _money(value: object, path: str, source: Path) -> float | None:
    """Valor em R$: número finito e não negativo, ou ausente."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise _failure(
            f"{source}: {path} inválido ({value!r}), esperado número em R$",
            _HINT_COSTS,
        )
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise _failure(
            f"{source}: {path} fora do domínio ({value!r}), esperado ≥ 0",
            _HINT_COSTS,
        )
    return number


def _cost_text(value: object, path: str, source: Path) -> str | None:
    """Procedência declarada (URL ou origem): texto não vazio, ou ausente."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _failure(
            f"{source}: {path} inválido ({value!r}), esperado texto não vazio",
            _HINT_COSTS,
        )
    return value.strip()


def _cost_date(value: object, path: str, source: Path) -> date | None:
    """Data de referência da tarifa: `AAAA-MM-DD` (YAML já lê como `date`)."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, dt.datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError as exc:
            raise _failure(
                f"{source}: {path} inválida ({value!r}), esperado AAAA-MM-DD",
                _HINT_COSTS,
            ) from exc
    raise _failure(
        f"{source}: {path} inválida ({value!r}), esperado AAAA-MM-DD",
        _HINT_COSTS,
    )


def _failure(message: str, hint: str) -> SourceFailure:
    """Estado/config inválido no formato do projeto (P-E)."""
    return SourceFailure(SourceError(code="bad_config", message=message, hint=hint))


__all__ = [
    "CONFIG_KEYS",
    "COST_KEYS",
    "DATA_DIR_ENV",
    "LOG_LEVELS",
    "REQUIRED_KEYS",
    "Config",
    "load_config",
    "load_cost_config",
    "parse_cost_config",
]
