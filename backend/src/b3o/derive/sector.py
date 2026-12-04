"""Classificação setorial da B3 (F19.13, contrato f19 §3.5, ADR-111) — **puro**.

Este módulo lê o XLSX oficial de classificação setorial (`SETOR / SUBSETOR /
SEGMENTO / EMISSOR / CÓDIGO / SEGMENTO DE NEGOCIAÇÃO`) e resolve papel → setor,
sem `openpyxl`/`pandas` (o `test` não tem) e **sem tocar o lake**: bytes entram,
linhas saem. O I/O (download, Parquet, estado) é `b3o.ingest.sector`.

Fatos medidos na fonte (03/12/2026, `data/out/f19-s10-2026-12-02/`):

- o XLSX tem **16.114 bytes** e 7 membros; a folha é `xl/worksheets/sheet1.xml`
  com **BOM UTF-8** — `ET.fromstring` recebe **bytes**, nunca `str` decodificado
  (`\ufeff` vira texto e o parser reclama de "declaration not at start");
- o cabeçalho ocupa **duas linhas** (2 e 3). A linha 3 tem `F = CÓDIGO`; as 10
  bandas repetidas também (`SETOR ECONÔMICO` em B, não `SETOR`) — por isso o
  cabeçalho é detectado pela **coluna F**, nunca por B;
- a área de dados usa semântica de célula mesclada **sem** `mergeCell`: `B/C/D`
  só aparecem na primeira linha do bloco (e quando o valor muda). O forward-fill
  é **independente por coluna** e o estado é **resetado em cada cabeçalho** — um
  bloco torto não herda o setor do anterior;
- 353 códigos de 4 caracteres (`^[A-Z0-9]{4}$`), 11 setores, 45 subsetores e 86
  segmentos; zero duplicado, zero inválido.

Regra de papel → código (medida, não inventada): `ticker[:4]` **com guarda de
sufixo** `^\\d{1,2}$` (`PETR4 → PETR`, `B3SA3 → B3SA`, `KLBN11 → KLBN`).
`ticker[:-1]` cairia de 163/269 para 151/269 em 02/12/2026 (perde 11 units) —
não trocar. ETF/índice/FII/BDR simplesmente não casam: `sector_unmapped`, nunca
setor derivado de nome ou ticker (ADR-111).

O que é publicado é **só** `iv_rel_sector_pts` e `sector_snapshot_on` (§3.5):
nome do setor, mediana e `n` ficam no mapa/`health`, fora da resposta.
"""

from __future__ import annotations

import io
import logging
import math
import re
import statistics
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Final

log = logging.getLogger(__name__)

NS: Final = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SHEET_FALLBACK: Final = "xl/worksheets/sheet1.xml"
CODE_RE: Final = re.compile(r"^[A-Z0-9]{4}$")
SUFFIX_RE: Final = re.compile(r"^\d{1,2}$")
COL_RE: Final = re.compile(r"[A-Z]+")
HEADER_CODES: Final = frozenset({"CÓDIGO", "CODIGO"})
HEADER_EMISSOR: Final = "NOME DE PREGÃO"

MIN_SECTOR_PAPERS: Final = 3
"""Piso do setor para publicar a mediana (`n = 3` publica — pode dar 0,0)."""

FLAG_SECTOR_UNMAPPED: Final = "sector_unmapped"
FLAG_SECTOR_TOO_SMALL: Final = "sector_too_small"
FLAG_SECTOR_SNAPSHOT_UNAVAILABLE: Final = "sector_snapshot_unavailable"

_HINT_PARSE = (
    "o XLSX da classificação setorial da B3 mudou de formato; guarde o bruto em "
    "sector_map/raw/ antes de mexer no parser (ADR-111)"
)


@dataclass(frozen=True, slots=True)
class SectorRow:
    """Uma linha de classificação (o `emissor` é só auditoria humana)."""

    code: str
    setor: str
    subsetor: str | None
    segmento: str | None
    emissor: str
    segmento_negociacao: str | None


@dataclass(frozen=True, slots=True)
class ParseReport:
    """Resultado do parser **com as contagens** da validação da §1.2 do plano."""

    rows: tuple[SectorRow, ...] = ()
    blocks: int = 0
    header_rows: int = 0
    empty_rows: int = 0
    bad_codes: tuple[str, ...] = ()
    duplicate_codes: tuple[str, ...] = ()
    incomplete_blocks: tuple[int, ...] = ()
    unnamed_rows: int = 0

    @property
    def codes(self) -> int:
        return len(self.rows)

    @property
    def sectors(self) -> int:
        return len({row.setor for row in self.rows})

    @property
    def subsectors(self) -> int:
        """Subsetores distintos **dentro do setor** (a hierarquia é aninhada)."""
        return len({(row.setor, row.subsetor) for row in self.rows if row.subsetor})

    @property
    def segments(self) -> int:
        return len(
            {
                (row.setor, row.subsetor, row.segmento)
                for row in self.rows
                if row.segmento
            }
        )

    @property
    def valid(self) -> bool:
        """Aceitação do parser: 353 códigos, 11 setores, zero anomalia (plano §1.2)."""
        return (
            self.codes > 0
            and self.sectors > 0
            and not self.bad_codes
            and not self.duplicate_codes
            and not self.incomplete_blocks
            and self.empty_rows == 0
            and self.unnamed_rows == 0
        )


@dataclass(frozen=True, slots=True)
class SectorBlock:
    """Bloco de IV relativa ao **setor** publicado em `relative` (§3.5).

    `sector_snapshot_on` vai **sempre** (é a data do snapshot da classificação);
    `None` acompanha `sector_snapshot_unavailable`. As três flags do setor saem
    em `flags` dentro do bloco `relative`, depois das do BOVA11, deduplicadas por
    `derive/relative.combine`.
    """

    iv_rel_sector_pts: float | None
    sector_snapshot_on: date | None
    flags: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "iv_rel_sector_pts": self.iv_rel_sector_pts,
            "sector_snapshot_on": self.sector_snapshot_on,
            "flags": list(self.flags),
        }


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _norm(value: str) -> str | None:
    """NFC + strip; vazio vira `None` (célula ausente e célula vazia são iguais)."""
    text = unicodedata.normalize("NFC", _text(value))
    return text or None


def _sheet_name(archive: zipfile.ZipFile) -> str:
    """`xl/worksheets/sheetN.xml` pelo `workbook.xml`/rels — nunca por posição."""
    names = set(archive.namelist())
    if SHEET_FALLBACK in names:
        return SHEET_FALLBACK
    try:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError) as exc:
        raise ValueError(f"XLSX sem folha de trabalho legível ({exc}); {_HINT_PARSE}") from exc
    rel_id = ""
    for sheet in workbook.iter():
        if sheet.tag.rsplit("}", 1)[-1] != "sheet":
            continue
        for key, value in sheet.attrib.items():
            if key.rsplit("}", 1)[-1] == "id":
                rel_id = value
        if rel_id:
            break
    targets: dict[str, str] = {}
    for rel in rels:
        identifier = rel.get("Id")
        target = rel.get("Target")
        if identifier and target:
            targets[identifier] = target
    target = targets.get(rel_id)
    if not target:
        raise ValueError(f"XLSX sem relação de folha para r:id={rel_id!r}; {_HINT_PARSE}")
    if target.startswith("/"):
        return target.lstrip("/")
    return f"xl/{target}" if not target.startswith("xl/") else target


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    """`sharedStrings.xml` na ordem dos `<si>` (rich text: junta todos os `<t>`)."""
    try:
        raw = archive.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    root = ET.fromstring(raw)
    return [
        "".join(node.text or "" for node in item.iter(f"{NS}t"))
        for item in root.findall(f"{NS}si")
    ]


def _cells(row: ET.Element, strings: list[str]) -> dict[str, str]:
    """Células da linha por **letra da coluna** (`r="B5"` → `B`), não por posição."""
    out: dict[str, str] = {}
    for cell in row.findall(f"{NS}c"):
        match = COL_RE.match(cell.get("r") or "")
        if not match:
            continue
        value = ""
        if cell.get("t") == "inlineStr":
            node = cell.find(f"{NS}is")
            if node is not None:
                value = "".join(part.text or "" for part in node.iter(f"{NS}t"))
        else:
            node = cell.find(f"{NS}v")
            value = "" if node is None else (node.text or "")
            if cell.get("t") == "s" and value:
                index = int(value)
                value = strings[index] if 0 <= index < len(strings) else ""
        out[match.group(0)] = value
    return out


def parse_classification(data: bytes) -> ParseReport:
    """XLSX (bytes) → `ParseReport`; cabeçalho por `F = CÓDIGO`, reset por banda.

    Linha de cabeçalho reseta `setor/subsetor/segmento`; `B/C/D` são forward-fill
    **independentes** na área de dados; bloco cuja primeira linha de dados não
    traz `B` é **descartado** (não se inventa setor). Código inválido é
    registrado e descartado; duplicado mantém o primeiro.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError(f"corpo não é um ZIP/XLSX válido ({exc}); {_HINT_PARSE}") from exc
    strings = _shared_strings(archive)
    root = ET.fromstring(archive.read(_sheet_name(archive)))

    rows: list[SectorRow] = []
    seen: set[str] = set()
    bad: list[str] = []
    duplicated: list[str] = []
    incomplete: list[int] = []
    header_rows = 0
    empty_rows = 0
    unnamed = 0
    blocks = 0
    setor = subsetor = segmento = ""
    block_started = False
    discard_block = False
    in_table = False

    for row in root.iter(f"{NS}row"):
        cells = _cells(row, strings)
        column_f = _text(cells.get("F")).upper()
        column_e = _text(cells.get("E")).upper()
        if column_f in HEADER_CODES or column_e == HEADER_EMISSOR:
            # Banda de cabeçalho: reseta o forward-fill (um bloco torto não herda
            # o setor do anterior). A primeira banda (topo) não conta: é o
            # cabeçalho da tabela; `header_rows` conta as repetidas. Linha antes
            # do primeiro cabeçalho é preâmbulo e não é dado.
            in_table = True
            setor = subsetor = segmento = ""
            block_started = False
            discard_block = False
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
            if not _text(cells.get("B")):
                number = row.get("r")
                incomplete.append(int(number) if number and number.isdigit() else blocks)
                discard_block = True
        if discard_block:
            continue
        if _text(cells.get("B")):
            setor = _norm(cells.get("B")) or ""
        if _text(cells.get("C")):
            subsetor = _norm(cells.get("C")) or ""
        if _text(cells.get("D")):
            segmento = _norm(cells.get("D")) or ""
        code = column_f
        if not code:
            unnamed += 1
            continue
        if not CODE_RE.match(code):
            bad.append(code)
            continue
        if code in seen:
            duplicated.append(code)
            continue
        seen.add(code)
        rows.append(
            SectorRow(
                code=code,
                setor=setor,
                subsetor=subsetor or None,
                segmento=segmento or None,
                emissor=_text(cells.get("E")),
                segmento_negociacao=_norm(cells.get("G")),
            )
        )

    if incomplete:
        log.warning(
            "classificação setorial: %d bloco(s) sem setor na primeira linha (%s); "
            "linhas descartadas, setor não é inventado",
            len(incomplete),
            incomplete,
        )
    return ParseReport(
        rows=tuple(rows),
        blocks=blocks,
        header_rows=header_rows,
        empty_rows=empty_rows,
        bad_codes=tuple(bad),
        duplicate_codes=tuple(duplicated),
        incomplete_blocks=tuple(incomplete),
        unnamed_rows=unnamed,
    )


def code_of_ticker(ticker: str, codes: Collection[str]) -> str | None:
    """Raiz de 4 caracteres do **papel** (`PETR4 → PETR`, `B3SA3 → B3SA`).

    `ticker[:-1]` é proibido: perde 11 units e quebra a cobertura de 163/269
    (medida em 02/12/2026). A guarda `^\\d{1,2}$` impede que um ticker mais longo
    cujo prefixo coincida com um código seja atribuído em silêncio. O código
    precisa existir no mapa; ETF/índice/FII/BDR devolvem `None` (`unmapped`).
    """
    text = _text(ticker).upper()
    if not text:
        return None
    if text in codes:
        return text
    if len(text) > 4 and SUFFIX_RE.fullmatch(text[4:]) and text[:4] in codes:
        return text[:4]
    return None


def sector_medians(
    sector_by_code: Mapping[str, str],
    iv_by_paper: Mapping[str, float | None],
) -> dict[str, tuple[float | None, int]]:
    """`setor -> (mediana das IV, n)` — o conjunto é o dos **papéis da sessão**.

    `iv_by_paper` são os `iv_atm_30d` da sessão consultada (todos os papéis de
    `metrics_underlying` com o `model_version` da sessão, não a página do
    `screen`). Papel sem IV não entra em `n`; a mediana **inclui o próprio
    papel** (é a leitura literal de `iv(papel) − mediana(setor)`). `n < 3` →
    `(None, n)`: ausência vira flag, nunca zero.
    """
    codes = set(sector_by_code)
    groups: dict[str, list[float]] = {}
    for paper, value in iv_by_paper.items():
        code = code_of_ticker(paper, codes)
        if code is None or value is None:
            continue
        number = float(value)
        if not math.isfinite(number):
            continue
        groups.setdefault(sector_by_code[code], []).append(number)
    result: dict[str, tuple[float | None, int]] = {}
    for sector, values in groups.items():
        n = len(values)
        result[sector] = (statistics.median(values) if n >= MIN_SECTOR_PAPERS else None, n)
    return result


def sector_block(
    iv_pct: float | None,
    code: str | None,
    sector_by_code: Mapping[str, str],
    medians: Mapping[str, tuple[float | None, int]],
    snapshot_on: date | None,
    *,
    map_present: bool,
) -> SectorBlock:
    """Bloco do setor para **um** papel (tabela de decisão da §5.1 do plano).

    A primeira regra que casa vence: mapa ausente → `null` +
    `sector_snapshot_unavailable`; código fora do mapa → `null` +
    `sector_unmapped`; papel sem IV → `null` (só `no_paper_iv`, que vem do
    BOVA); setor com `n < 3` → `null` + `sector_too_small`; snapshot
    desconhecido → valor + `sector_snapshot_unavailable`; senão `iv − mediana`.
    `sector_unmapped` não acompanha `sector_too_small`.
    """
    if not map_present:
        return SectorBlock(None, snapshot_on, (FLAG_SECTOR_SNAPSHOT_UNAVAILABLE,))
    if code is None or code not in sector_by_code:
        return SectorBlock(None, snapshot_on, (FLAG_SECTOR_UNMAPPED,))
    sector = sector_by_code[code]
    number = None if iv_pct is None else float(iv_pct)
    if number is None or not math.isfinite(number):
        return SectorBlock(None, snapshot_on, ())
    median, count = medians.get(sector, (None, 0))
    if median is None or count < MIN_SECTOR_PAPERS:
        return SectorBlock(None, snapshot_on, (FLAG_SECTOR_TOO_SMALL,))
    flags: list[str] = []
    if snapshot_on is None:
        flags.append(FLAG_SECTOR_SNAPSHOT_UNAVAILABLE)
    return SectorBlock(number - median, snapshot_on, tuple(flags))


__all__ = [
    "FLAG_SECTOR_SNAPSHOT_UNAVAILABLE",
    "FLAG_SECTOR_TOO_SMALL",
    "FLAG_SECTOR_UNMAPPED",
    "MIN_SECTOR_PAPERS",
    "ParseReport",
    "SectorBlock",
    "SectorRow",
    "code_of_ticker",
    "parse_classification",
    "sector_block",
    "sector_medians",
]
