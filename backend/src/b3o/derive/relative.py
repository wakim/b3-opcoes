"""IV relativa ao BOVA11 (F19.12) e ao setor (F19.13) — PURO: número entra, número sai.

Entradas: `metrics_underlying.iv_atm_30d` do papel e de BOVA11 na **mesma
sessão**, já em % a.a. (30,17 = 30,17% a.a. — não converter). A leitura do lake,
o filtro por `model_version` e o alinhamento por sessão ficam para a integração
em `query/service.py`; esta camada recebe apenas os pares já alinhados, do mais
antigo para a sessão corrente (o último par é o de hoje).

A parte do **setor** (F19.13, ADR-111) mora em `b3o.derive.sector`
(`code_of_ticker`, `sector_medians`, `SectorBlock`) e entra aqui só pela
composição `combine`, para o `service` continuar importando um caminho só.

O percentil reusado é `b3o.derive.vrp.percentile_inclusive`
(`backend/src/b3o/derive/vrp.py:94`, extraída de `iv_percentile_252` na linha 119
sem mudar o número): a mesma conta inclusiva `100·#{v <= hoje}/n` de `_pct_252`
(`query/service.py:8274` nesta revisão, usado por `iv_pct_252` no `context`) e de
`_skew_pct_block` (`query/service.py:8949`, usado por `rr25_pct_252`), com piso
de 60 observações.
As duas funções do `service.py` são **embutidas** e não são importáveis daqui:
ao mexer no `service.py`, extraia-as para chamar o helper de `derive/vrp.py` —
não reescreva a fórmula nem crie um terceiro percentil.

Flags de ausência: o contrato `docs/contratos/f19.md` §3.5 nomeia
`no_paper_iv`/`no_bova_iv` e `warmup_short` (são essas que este módulo publica).
O brief do executor escreveu `no_iv_paper`/`no_iv_bova`; a divergência foi
reportada ao dono do pacote — o contrato é a fonte da verdade.

Nada aqui julga "caro" ou "barato": `iv_rel_bova_pts` é diferença de nível de IV
na mesma sessão, e o percentil é a posição do próprio diferencial na janela.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from b3o.derive.sector import SectorBlock
from b3o.derive.vrp import percentile_inclusive

WINDOW = 252
"""Sessões do lake da janela do percentil (não dias corridos)."""

MIN_OBS = 60
"""Piso de diferenciais válidos, mesma convenção de `rr25_pct_252` (spec §22.2)."""

FLAG_NO_PAPER_IV = "no_paper_iv"
FLAG_NO_BOVA_IV = "no_bova_iv"
FLAG_WARMUP_SHORT = "warmup_short"


@dataclass(frozen=True)
class RelativeBlock:
    """Bloco pronto para publicar em `screen?include=relative` e no `context`."""

    iv_rel_bova_pts: float | None
    iv_rel_bova_pct_252: float | None
    n_obs_iv_rel_bova: int
    flags: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        """Dicionário com as chaves do contrato (flags em lista, como no `screen`)."""
        return {
            "iv_rel_bova_pts": self.iv_rel_bova_pts,
            "iv_rel_bova_pct_252": self.iv_rel_bova_pct_252,
            "n_obs_iv_rel_bova": self.n_obs_iv_rel_bova,
            "flags": list(self.flags),
        }


def _number(value: object) -> float | None:
    """Número finito ou `None` — `NaN`/`inf` não viram diferença publicada."""
    if value is None:
        return None
    number = float(value)  # type: ignore[arg-type]
    return number if math.isfinite(number) else None


def iv_rel_pts(iv_paper_pct: float | None, iv_bova_pct: float | None) -> float | None:
    """`iv_atm_30d(papel) − iv_atm_30d(BOVA11)` em **pontos de vol**.

    As duas entradas já estão em % a.a. (`metrics_underlying.iv_atm_30d`); a
    subtração é direta, sem conversão. Qualquer uma ausente/não finita → `None`.
    As flags `no_paper_iv`/`no_bova_iv` são montadas por `iv_rel_bova` (a assinatura
    desta função devolve só o número, como pedido no pacote).
    """
    paper = _number(iv_paper_pct)
    bova = _number(iv_bova_pct)
    if paper is None or bova is None:
        return None
    return paper - bova


def iv_rel_bova(
    history: Sequence[tuple[float | None, float | None]],
    *,
    window: int = WINDOW,
    min_obs: int = MIN_OBS,
) -> RelativeBlock:
    """Bloco completo de IV relativa ao BOVA11 para a sessão corrente.

    `history` = pares `(iv_atm_30d do papel, iv_atm_30d do BOVA11)` por sessão,
    do mais antigo ao mais recente, **já filtrados para um único `model_version`**
    e alinhados pelo calendário do lake. O último par é a sessão consultada.

    Sessões em que falta alguma IV não entram na série de diferenciais (ausência
    não vira zero). Sem diferencial de hoje, `iv_rel_bova_pct_252` é `null` —
    não há posição a ranquear (as flags de IV ausente já dizem o motivo). Com
    diferencial de hoje e menos de 60 válidos na janela → `null` +
    `warmup_short`. Com 60 ou mais, usa `percentile_inclusive` de `derive/vrp.py`.
    """
    pairs = list(history)[-window:]
    paper_today, bova_today = pairs[-1] if pairs else (None, None)
    pts = iv_rel_pts(paper_today, bova_today)

    flags: list[str] = []
    if _number(paper_today) is None:
        flags.append(FLAG_NO_PAPER_IV)
    if _number(bova_today) is None:
        flags.append(FLAG_NO_BOVA_IV)

    diffs: list[float] = []
    for paper, bova in pairs:
        diff = iv_rel_pts(paper, bova)
        if diff is not None:
            diffs.append(diff)

    if pts is None or len(diffs) < min_obs:
        pct: float | None = None
        if pts is not None:
            flags.append(FLAG_WARMUP_SHORT)
    else:
        pct = percentile_inclusive(diffs, window=window, min_obs=min_obs)

    return RelativeBlock(
        iv_rel_bova_pts=pts,
        iv_rel_bova_pct_252=pct,
        n_obs_iv_rel_bova=len(diffs),
        flags=tuple(flags),
    )


def combine(bova: RelativeBlock, sector: SectorBlock) -> dict[str, object]:
    """Bloco `relative` publicado: 4 chaves do BOVA + 2 do setor + `flags` única.

    F19.13 (contrato f19 §3.5): `iv_rel_sector_pts` e `sector_snapshot_on` entram
    ao lado das chaves do BOVA11. As flags saem **dentro** do bloco, BOVA
    primeiro e setor depois, deduplicadas por `dict.fromkeys` (a ordem é a da
    leitura e não muda o número). O `flags` do setor nunca vai para o `flags` de
    topo do `context` — a resposta padrão não pode mudar.
    """
    out = bova.as_dict()
    payload = sector.as_dict()
    out.update({key: value for key, value in payload.items() if key != "flags"})
    out["flags"] = list(dict.fromkeys([*bova.flags, *sector.flags]))
    return out


__all__ = [
    "MIN_OBS",
    "WINDOW",
    "RelativeBlock",
    "SectorBlock",
    "combine",
    "iv_rel_bova",
    "iv_rel_pts",
]
