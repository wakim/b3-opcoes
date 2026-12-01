"""F15.0 — captura, no navegador, o `Name` dos exports de aluguel do BDI.

Roda **só** no serviço `bench` (que tem Playwright e não tem `b3o`/`httpx`):

    podman compose --profile bench run --rm bench python probe_bdi_capture.py

O `working_dir` do bench é `/scripts` (bind somente leitura de `backend/scripts`);
as saídas vão para `/data/out/f15ctx-fontes-AAAA-MM-DD/`, que é bind de escrita.
O `probe_sources.py` lê `bdi-capture.json` do mesmo diretório (campo
`captured[].post_data.Name`), por isso a estrutura de saída é preservada.

Estratégia (a página é uma SPA React instável, sem contrato de DOM):

1. `goto` com até 4 tentativas e espera **ativa** por texto (o `body` começa com
   0 caracteres e cresce; `net::ERR_NETWORK_CHANGED` é comum).
2. Mapa de navegação: clica cada seção do menu (rótulos medidos: "Renda fixa",
   "Renda variável", "Derivativos", "Outros dados"), fotografa o texto, os itens
   clicáveis, os links e um PNG; os itens que **aparecem depois** do clique são
   os candidatos a submenu ("Resumo", "Derivativos de balcão", "Derivativos de
   bolsa", …), e cada um é aberto e fotografado do mesmo jeito.
3. Alvo: em cada nó do mapa, procura itens cujo texto contenha indício de
   aluguel (`emprest`, `aluguel`, `lending`, `btc`), reabre o nó e clica o item.
4. Export: procura "Exportar CSV"/"Exportar"/"Export" (e `title`/`aria-label` com
   `export|csv|baixar|download`), clica e **escuta** o POST
   `https://arquivos.b3.com.br/bdi/table/export/csv`. O corpo JSON do request é
   gravado inteiro (é o que falta: o `Name`) e o CSV da resposta, em arquivo
   separado por tabela (primeiros 200 KB).

O preâmbulo do CSV varia por dia (AGENTS), então nada é lido por posição fixa —
o bruto é guardado. Nenhum `Name` é inventado: só entra o que o próprio site
enviou. Se não chegar a nenhuma tabela, `status: fail` + `notes` com o ponto
exato da parada, os rótulos vistos e os arquivos de evidência.

`bdi-capture.json` traz, além do que o `probe_sources.py` lê (`captured`):
`status` (`ok` = algum `Name` capturado; `partial` = rótulo de aluguel visto ou
POST sem `Name`; `fail` = nada), `status_reason`, `names`, `observed_table_names`
(nomes que apareceram nas requisições `GET /bdi/table/<Name>/…`, sem export),
`navigation_map` (seções, submenus e os textos vistos), `requests` (todo tráfego
`/bdi/table/…` com headers e corpo), `downloads`, `evidence` e `notes`.
Cada passo deixa `.txt` (texto do body), `-items.json` (todo elemento clicável,
com `href`) e `.png` no diretório de saída.

Cliques são feitos por JS (`element.click()`): o `<div class="modal-drop">` que
sobra do menu intercepta ponteiro e derrubaria o clique do Playwright; o evento
sintético borbulha até o listener do React do mesmo jeito.
"""

from __future__ import annotations

import json
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from playwright.sync_api import Download, Page, Request, Response, sync_playwright

TABLES_URL = "https://arquivos.b3.com.br/bdi/tabelas"
TABLE_MARK = "/bdi/table/"
EXPORT_MARK = "/bdi/table/export/csv"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TZ = ZoneInfo("America/Sao_Paulo")
GOTO_ATTEMPTS = 4
READY_MIN_CHARS = 100
RAW_LIMIT = 200_000
EXPORT_WAIT_S = 25.0
RESPONSE_WAIT_S = 20.0
SUBMENU_LIMIT = 8
MAX_EXPORTS = 6
CLICK_LIMIT = 140
MAP_ITEMS_IN_JSON = 80
KEEP_HEADERS = (
    "user-agent",
    "accept",
    "content-type",
    "referer",
    "origin",
    "cookie",
    "x-xsrf-token",
    "authorization",
)
SECTIONS = ("Derivativos", "Outros dados", "Renda variável", "Renda fixa", "Clearing")
HINTS = ("emprest", "aluguel", "lending", "btc")
KNOWN_LABELS = ("Empréstimos de Ativos – Posição em Aberto", "Empréstimos Registrados")
EXPORT_LABELS = ("Exportar CSV", "Exportar", "Export", "CSV", "Baixar CSV")
CONSULT_LABELS = ("Consultar", "Buscar", "Pesquisar", "Aplicar")
BLOCKED = (
    "pdf",
    "baixar",
    "download",
    "export",
    "idioma",
    "english",
    "portugues",
    "anterior",
    "proxima",
    "pagina",
    "entrar",
    "login",
    "termos",
    "privacidade",
    "voltar",
    "inicio",
)

COLLECT_JS = """
() => {
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const sel = 'a,button,[role="menuitem"],[role="tab"],[role="option"],'
    + '[role="treeitem"],[role="button"],[role="link"],li,label,td,span,div,p,'
    + 'h1,h2,h3,h4,h5,h6';
  const seen = new Set();
  const out = [];
  for (const el of document.querySelectorAll(sel)) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const text = norm(el.innerText || el.textContent);
    if (!text || text.length > 200) continue;
    let shadowed = false;
    for (const child of el.children) {
      if (norm(child.innerText || child.textContent) === text) { shadowed = true; break; }
    }
    if (shadowed) continue;
    const href = el.getAttribute('href') || '';
    const key = text + '|' + href;
    if (seen.has(key)) continue;
    seen.add(key);
    let cls = '';
    try { cls = String(el.className || '').slice(0, 80); } catch (err) { cls = ''; }
    out.push({
      tag: el.tagName.toLowerCase(),
      text: text.slice(0, 200),
      href: href.slice(0, 300),
      role: el.getAttribute('role') || '',
      title: el.getAttribute('title') || '',
      aria: el.getAttribute('aria-label') || '',
      cls: cls,
    });
    if (out.length >= 600) break;
  }
  return out;
}
"""

CLICK_JS = """
(args) => {
  const norm = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const target = norm(args.text);
  if (!target) return { ok: false, reason: 'empty_text' };
  const sel = 'a,button,[role="menuitem"],[role="tab"],[role="option"],'
    + '[role="treeitem"],[role="button"],[role="link"],li,label,span,div,p,td';
  const rank = (el) => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').toLowerCase();
    if (tag === 'a' || tag === 'button') return 0;
    if (['menuitem', 'tab', 'option', 'treeitem', 'button', 'link'].includes(role)) return 1;
    if (tag === 'li' || tag === 'label') return 2;
    return 3;
  };
  const matches = [];
  for (const el of document.querySelectorAll(sel)) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const text = norm(el.innerText || el.textContent);
    if (!text) continue;
    if (args.exact ? text !== target : !text.includes(target)) continue;
    matches.push({ el: el, len: text.length, rank: rank(el), text: text });
  }
  if (!matches.length) return { ok: false, reason: 'no_match' };
  matches.sort((a, b) => (a.rank - b.rank) || (a.len - b.len));
  const best = matches[0];
  try {
    best.el.scrollIntoView({ block: 'center', inline: 'center' });
    best.el.click();
  } catch (err) {
    return { ok: false, reason: String(err) };
  }
  return { ok: true, tag: best.el.tagName.toLowerCase(), text: best.text.slice(0, 160),
           rank: best.rank, matches: matches.length };
}
"""

EXPORT_ATTR_JS = """
() => {
  const norm = (s) => (s || '').toLowerCase();
  const words = ['export', 'csv', 'baixar', 'download'];
  const nodes = document.querySelectorAll('[title],[aria-label],[data-tooltip],button,a');
  for (const el of nodes) {
    const attrs = [el.getAttribute('title'), el.getAttribute('aria-label'),
                   el.getAttribute('data-tooltip'), el.innerText];
    const text = norm(attrs.filter(Boolean).join(' '));
    if (!text) continue;
    if (!words.some((w) => text.includes(w))) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    try {
      el.scrollIntoView({ block: 'center' });
      el.click();
    } catch (err) {
      continue;
    }
    return { ok: true, text: text.slice(0, 160) };
  }
  return { ok: false, reason: 'no_attribute_match' };
}
"""

SEARCH_JS = """
(term) => {
  const inputs = Array.from(document.querySelectorAll('input'));
  const hit = inputs.find((el) => {
    const ph = (el.getAttribute('placeholder') || '').toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    return type === 'search' || ph.includes('buscar') || ph.includes('pesquis')
      || ph.includes('filtr');
  });
  if (!hit) return { ok: false, reason: 'no_search_box' };
  const rect = hit.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return { ok: false, reason: 'hidden' };
  hit.focus();
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(hit, term);
  hit.dispatchEvent(new Event('input', { bubbles: true }));
  hit.dispatchEvent(new Event('change', { bubbles: true }));
  return { ok: true, placeholder: hit.getAttribute('placeholder') || '' };
}
"""

DISMISS_JS = """
() => {
  const nodes = document.querySelectorAll('.modal-drop, .modal-backdrop, .overlay');
  nodes.forEach((el) => { el.style.pointerEvents = 'none'; });
  return nodes.length;
}
"""


def _norm(text: str) -> str:
    """Minúsculas, sem acento e com espaço simples — comparação de rótulo."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.lower().split())


def _slug(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    slug = "".join(char if char.isalnum() else "-" for char in plain.lower())
    parts = [part for part in slug.split("-") if part]
    return "-".join(parts)[:60] or "sem-nome"


def _pick_headers(headers: dict[str, str]) -> dict[str, str]:
    picked: dict[str, str] = {}
    for key, value in headers.items():
        if key.lower() in KEEP_HEADERS:
            picked[key.lower()] = str(value)[:1_000]
    return picked


def _table_name_from_url(url: str) -> str | None:
    """`/bdi/table/<Name>/<date>/…` → `<Name>`; o export (`/export/csv`) não é tabela."""
    path = url.split("?", 1)[0]
    index = path.find(TABLE_MARK)
    if index < 0:
        return None
    rest = path[index + len(TABLE_MARK):].strip("/")
    if not rest:
        return None
    name = rest.split("/", 1)[0]
    if not name or name == "export":
        return None
    return name


class Probe:
    """Navegação + captura da rede. Todo passo deixa arquivo em `out`."""

    def __init__(self, page: Page, out: Path) -> None:
        self.page = page
        self.out = out
        self.notes: list[str] = []
        self.evidence: list[str] = []
        self.captured: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self.responses: dict[int, Response] = {}
        self.observed: dict[str, list[str]] = {}
        self.map: list[dict[str, Any]] = []
        self.downloads: list[str] = []
        self.stage = "start"
        self.clicks = 0
        self.final_url = ""
        self.opened = False
        self.exported_labels: set[str] = set()

    # ------------------------------------------------------------------ rede
    def on_request(self, request: Request) -> None:
        if TABLE_MARK not in request.url:
            return
        entry: dict[str, Any] = {
            "method": request.method,
            "url": request.url,
            "stage": self.stage,
            "at": datetime.now(TZ).isoformat(timespec="seconds"),
            "headers": _pick_headers(request.headers),
            "post_data": None,
            "post_data_raw": "",
        }
        if request.method == "POST":
            try:
                raw = request.post_data or ""
            except Exception as exc:  # noqa: BLE001 - bruto é evidência
                raw = ""
                entry["post_data_note"] = f"{type(exc).__name__}: {exc}"
            entry["post_data_raw"] = raw[:RAW_LIMIT]
            try:
                entry["post_data"] = json.loads(raw) if raw else None
            except ValueError:
                entry["post_data"] = None
        name = _table_name_from_url(request.url)
        if name:
            self.observed.setdefault(name, []).append(request.url)
        self.requests.append(entry)
        if request.method == "POST" and EXPORT_MARK in request.url:
            self.captured.append(entry)
            self.notes.append(
                f"POST de export capturado no estágio '{self.stage}': "
                f"{json.dumps(entry['post_data'], ensure_ascii=False)[:300]}"
            )

    def on_response(self, response: Response) -> None:
        if TABLE_MARK not in response.url:
            return
        entry = next(
            (item for item in reversed(self.requests)
             if item["url"] == response.url and "status" not in item),
            None,
        )
        if entry is None:
            return
        entry["status"] = response.status
        try:
            entry["content_type"] = response.headers.get("content-type", "")
        except Exception:  # noqa: BLE001 - header é bônus
            entry["content_type"] = ""
        # `id(entry)` só vale em memória; o corpo é lido depois, fora do handler.
        self.responses[id(entry)] = response

    def on_download(self, download: Download) -> None:
        name = download.suggested_filename
        self.downloads.append(name)
        self.notes.append(f"o navegador iniciou um download ('{name}'), não um POST de export")

    # ------------------------------------------------------------ utilitários
    def body_text(self) -> str:
        try:
            return self.page.locator("body").inner_text(timeout=5_000)
        except Exception:  # noqa: BLE001 - SPA pode estar navegando
            return ""

    def wait_text(self, min_chars: int = 0, *, timeout_ms: int = 30_000) -> str:
        deadline = time.monotonic() + timeout_ms / 1_000.0
        text = self.body_text()
        while len(text) < min_chars and time.monotonic() < deadline:
            self.page.wait_for_timeout(500)
            text = self.body_text()
        return text

    def save_text(self, name: str, text: str) -> str:
        filename = f"{name}.txt"
        (self.out / filename).write_text(text[:RAW_LIMIT], encoding="utf-8")
        ref = f"{self.out.name}/{filename}"
        self.evidence.append(ref)
        return ref

    def dismiss_overlays(self) -> None:
        try:
            self.page.evaluate(DISMISS_JS)
        except Exception:  # noqa: BLE001 - overlay ausente não é erro
            pass

    def click(self, text: str, *, exact: bool = False, stage: str = "") -> bool:
        label = stage or text
        if self.clicks >= CLICK_LIMIT:
            self.notes.append(f"limite de {CLICK_LIMIT} cliques atingido; '{label}' não clicado")
            return False
        self.dismiss_overlays()
        try:
            result = self.page.evaluate(CLICK_JS, {"text": text, "exact": exact})
        except Exception as exc:  # noqa: BLE001 - clique é tentativa, não contrato
            self.notes.append(f"clique '{label}' falhou no JS: {type(exc).__name__}: {exc}")
            return False
        if not result or not result.get("ok"):
            reason = result.get("reason") if isinstance(result, dict) else "sem_resultado"
            self.notes.append(f"clique '{label}': sem alvo ({reason})")
            return False
        self.clicks += 1
        self.notes.append(
            f"clique '{label}' → <{result.get('tag')}> '{result.get('text')}' "
            f"({result.get('matches')} candidato(s))"
        )
        self.page.wait_for_timeout(1_500)
        self.adopt_new_page()
        return True

    def adopt_new_page(self) -> None:
        """O site pode abrir a tabela em outra aba; sem isso o export fica sem escuta."""
        try:
            pages = self.page.context.pages
        except Exception:  # noqa: BLE001 - contexto já fechado
            return
        for candidate in pages:
            if candidate is self.page or candidate.is_closed():
                continue
            try:
                url = candidate.url
            except Exception:  # noqa: BLE001
                continue
            if "arquivos.b3.com.br" in url:
                self.notes.append(f"adotando aba aberta pelo site: {url}")
                self.page = candidate
                return

    def has_export_button(self) -> bool:
        """Pré-checagem barata: só vale procurar o botão se ele aparece no texto da página."""
        return "export" in _norm(self.body_text())

    def snapshot(self, name: str) -> tuple[str, list[dict[str, Any]]]:
        self.page.wait_for_timeout(400)
        text = self.body_text()
        self.save_text(name, text)
        try:
            items = self.page.evaluate(COLLECT_JS)
        except Exception as exc:  # noqa: BLE001 - coleta é evidência
            self.notes.append(f"coleta de itens falhou em '{name}': {type(exc).__name__}: {exc}")
            items = []
        filename = f"{name}-items.json"
        (self.out / filename).write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.evidence.append(f"{self.out.name}/{filename}")
        try:
            shot = f"{name}.png"
            self.page.screenshot(path=str(self.out / shot))
            self.evidence.append(f"{self.out.name}/{shot}")
        except Exception:  # noqa: BLE001 - screenshot é bônus
            pass
        return text, items

    def search(self, term: str) -> bool:
        try:
            result = self.page.evaluate(SEARCH_JS, term)
        except Exception:  # noqa: BLE001 - busca é atalho, não requisito
            return False
        if not result or not result.get("ok"):
            return False
        self.notes.append(
            f"filtro de busca usado com '{term}' "
            f"(placeholder '{result.get('placeholder')}')"
        )
        self.page.wait_for_timeout(1_200)
        return True

    # ---------------------------------------------------------------- abertura
    def open(self) -> None:
        last = ""
        for attempt in range(1, GOTO_ATTEMPTS + 1):
            try:
                self.page.goto(TABLES_URL, wait_until="domcontentloaded", timeout=90_000)
            except Exception as exc:  # noqa: BLE001 - SPA instável (ERR_NETWORK_CHANGED)
                last = f"{type(exc).__name__}: {exc}"
                self.notes.append(f"goto {attempt}/{GOTO_ATTEMPTS} falhou: {last}")
                time.sleep(2.0 * attempt)
                continue
            text = self.wait_text(READY_MIN_CHARS, timeout_ms=30_000)
            self.final_url = self.page.url
            self.save_text(f"bdi-goto-attempt-{attempt}", text)
            if len(text) >= READY_MIN_CHARS:
                self.opened = True
                self.notes.append(
                    f"página carregada na tentativa {attempt}: {len(text)} caracteres; "
                    f"url final {self.final_url}"
                )
                return
            self.notes.append(
                f"goto {attempt}/{GOTO_ATTEMPTS}: body com {len(text)} caracteres "
                f"(< {READY_MIN_CHARS}); url {self.page.url}"
            )
            time.sleep(2.0 * attempt)
        self.notes.append(f"não foi possível carregar {TABLES_URL}: {last}")

    # ------------------------------------------------------------------- mapa
    @staticmethod
    def nav_like(text: str) -> bool:
        norm = _norm(text)
        if not norm or len(norm) > 48:
            return False
        return not any(word in norm for word in BLOCKED)

    def submenus(
        self,
        base_keys: set[tuple[str, str]],
        items: list[dict[str, Any]],
        *,
        allow_all: bool = False,
    ) -> list[str]:
        fresh = [item for item in items if (item["text"], item["href"]) not in base_keys]
        if not fresh and allow_all:
            # menu já aberto na carga inicial: usa o que está visível, menos as seções
            section_norms = {_norm(label) for label in SECTIONS}
            fresh = [item for item in items if _norm(item["text"]) not in section_norms]
        out: list[str] = []
        seen: set[str] = set()
        for item in fresh:
            text = item["text"]
            norm = _norm(text)
            if norm in seen or not self.nav_like(text):
                continue
            seen.add(norm)
            out.append(text)
        return out[:SUBMENU_LIMIT]

    def goto_node(self, node: dict[str, Any]) -> bool:
        section = node["section"]
        opened = self.click(section, stage=f"seção:{section}")
        submenu = node.get("submenu")
        if not submenu:
            return opened
        if self.click(submenu, stage=f"submenu:{submenu}"):
            return True
        # clicar de novo na seção pode ter fechado o menu: reabre e tenta outra vez
        self.click(section, stage=f"seção-de-novo:{section}")
        return self.click(submenu, stage=f"submenu-de-novo:{submenu}")

    def explore(self) -> None:
        _, base_items = self.snapshot("bdi-page-initial")
        base_keys = {(item["text"], item["href"]) for item in base_items}
        for section in SECTIONS:
            if not self.click(section, stage=f"seção:{section}"):
                continue
            _, items = self.snapshot(f"bdi-section-{_slug(section)}")
            self.map.append({"section": section, "submenu": None, "items": items})
            if self.search("emprest"):
                _, items = self.snapshot(f"bdi-section-{_slug(section)}-busca")
                self.map[-1]["items"] = items
            for submenu in self.submenus(base_keys, items, allow_all=True):
                if not self.goto_node({"section": section, "submenu": submenu}):
                    continue
                _, sub_items = self.snapshot(
                    f"bdi-sub-{_slug(section)}-{_slug(submenu)}"
                )
                self.map.append(
                    {"section": section, "submenu": submenu, "items": sub_items}
                )
            self.write()
        self.notes.append(f"mapa de navegação: {len(self.map)} nós")

    # ---------------------------------------------------------------- captura
    @staticmethod
    def hit_text(text: str) -> bool:
        norm = _norm(text)
        if not norm or len(norm) > 160:
            return False
        return any(hint in norm for hint in HINTS)

    def click_export(self) -> bool:
        for label in EXPORT_LABELS:
            if self.click(label, stage=f"export:'{label}'"):
                return True
        try:
            result = self.page.evaluate(EXPORT_ATTR_JS)
        except Exception:  # noqa: BLE001 - último recurso
            return False
        if result and result.get("ok"):
            self.clicks += 1
            self.notes.append(f"clique de export por atributo: '{result.get('text')}'")
            self.page.wait_for_timeout(1_500)
            return True
        self.notes.append(f"nenhum botão de export reconhecido ({result})")
        return False

    def export_here(self, label: str) -> None:
        before = len(self.captured)
        if not self.click_export():
            for consult in CONSULT_LABELS:
                if self.click(consult, stage=f"consultar:'{consult}'") and self.click_export():
                    break
            else:
                self.notes.append(f"'{label}': export não disparado (sem botão de export)")
                return
        deadline = time.monotonic() + EXPORT_WAIT_S
        while len(self.captured) == before and time.monotonic() < deadline:
            self.page.wait_for_timeout(500)
        if len(self.captured) == before:
            self.notes.append(
                f"'{label}': export clicado, mas nenhum POST em {EXPORT_MARK} "
                f"em {EXPORT_WAIT_S:.0f} s"
            )
            return
        new_items = self.captured[before:]
        body_deadline = time.monotonic() + RESPONSE_WAIT_S
        while time.monotonic() < body_deadline:
            if all(id(item) in self.responses for item in new_items):
                break
            self.page.wait_for_timeout(500)
        for item in new_items:
            item["clicked_label"] = label
            self.read_body(item)
        self.write()

    def read_body(self, item: dict[str, Any]) -> None:
        response = self.responses.pop(id(item), None)
        if response is None:
            item["body_note"] = "sem objeto de resposta (POST sem header ou download)"
            return
        try:
            body = response.text()
        except Exception as exc:  # noqa: BLE001 - corpo é bônus, o Name já está salvo
            item["body_note"] = f"{type(exc).__name__}: {exc}"
            return
        name = "sem-name"
        payload = item.get("post_data")
        if isinstance(payload, dict) and payload.get("Name"):
            name = str(payload["Name"])
        filename = f"bdi-export-{_slug(name)}.csv"
        (self.out / filename).write_text(body[:RAW_LIMIT], encoding="utf-8")
        item["body_file"] = f"{self.out.name}/{filename}"
        item["body_len"] = len(body)
        item["encoding_hint"] = "utf-8-sig" if body[:1] == "\ufeff" else "sem-bom"
        item["no_data_marker"] = "nenhum resultado" in body[:4_000].lower()
        item["body_head"] = body[:2_000]
        self.evidence.append(item["body_file"])

    def name_count(self) -> int:
        return sum(
            1
            for item in self.captured
            if isinstance(item.get("post_data"), dict) and item["post_data"].get("Name")
        )

    def capture_targets(self) -> None:
        exports = 0
        for node in self.map:
            hits = [item for item in node["items"] if self.hit_text(item["text"])]
            if not hits:
                continue
            where = node["section"]
            if node["submenu"]:
                where = f"{node['section']} / {node['submenu']}"
            self.notes.append(f"nó '{where}': {len(hits)} item(ns) com indício de aluguel")
            if not self.goto_node(node):
                self.notes.append(f"nó '{where}': não reabriu; itens não clicados")
                continue
            self.search("emprest")
            if self.has_export_button():
                self.export_here(f"{where} (página do nó)")
            for hit in hits[:MAX_EXPORTS]:
                text = hit["text"]
                if _norm(text) in self.exported_labels:
                    continue
                if exports >= MAX_EXPORTS:
                    self.notes.append(f"limite de {MAX_EXPORTS} exports atingido")
                    return
                known = _norm(text) in {_norm(label) for label in KNOWN_LABELS}
                self.notes.append(
                    f"abrindo tabela '{text}'" + (" (rótulo medido no prompt)" if known else "")
                )
                if not self.click(text, stage=f"tabela:'{text}'"):
                    continue
                self.snapshot(f"bdi-table-{_slug(text)}")
                exports += 1
                before = self.name_count()
                self.export_here(text)
                if self.name_count() > before:
                    self.exported_labels.add(_norm(text))
                self.write()

    # ----------------------------------------------------------------- saída
    def result(self) -> dict[str, Any]:
        names = sorted(
            {
                str(item["post_data"]["Name"])
                for item in self.captured
                if isinstance(item.get("post_data"), dict) and item["post_data"].get("Name")
            }
        )
        hints = [
            item["text"] for node in self.map for item in node["items"]
            if self.hit_text(item["text"])
        ]
        if names:
            status = "ok"
            reason = f"{len(names)} Name(s) capturado(s) no corpo do POST de export"
        elif hints:
            status = "partial"
            reason = "rótulo de aluguel visto, mas nenhum POST de export com Name"
        elif self.captured:
            status = "partial"
            reason = "POST de export capturado, mas sem o campo Name"
        else:
            status = "fail"
            reason = "nenhum Name capturado e nenhum rótulo de aluguel encontrado"
        return {
            "source": "bdi_lending_capture",
            "status": status,
            "status_reason": reason,
            "url": TABLES_URL,
            "final_url": self.final_url,
            "names": names,
            "captured": self.captured,
            "observed_table_names": [
                {"name": name, "urls": urls[:5]} for name, urls in sorted(self.observed.items())
            ],
            "navigation_map": [
                {
                    "section": node["section"],
                    "submenu": node["submenu"],
                    "n_items": len(node["items"]),
                    "items": [item["text"] for item in node["items"][:MAP_ITEMS_IN_JSON]],
                }
                for node in self.map
            ],
            "requests": self.requests,
            "downloads": self.downloads,
            "evidence": self.evidence,
            "notes": self.notes,
        }

    def write(self) -> Path:
        path = self.out / "bdi-capture.json"
        path.write_text(
            json.dumps(self.result(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


def main() -> int:
    today = datetime.now(TZ).date().isoformat()
    out = Path("/data/out") / f"f15ctx-fontes-{today}"
    out.mkdir(parents=True, exist_ok=True)

    probe: Probe | None = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=UA,
                locale="pt-BR",
                viewport={"width": 1440, "height": 900},
                accept_downloads=True,
            )
            page = context.new_page()
            probe = Probe(page, out)
            page.on("request", probe.on_request)
            page.on("response", probe.on_response)
            page.on("download", probe.on_download)

            def watch_new_page(new_page: Page) -> None:
                new_page.on("request", probe.on_request)
                new_page.on("response", probe.on_response)
                new_page.on("download", probe.on_download)

            context.on("page", watch_new_page)
            try:
                probe.open()
                if probe.opened:
                    probe.explore()
                    probe.capture_targets()
            except Exception as exc:  # noqa: BLE001 - o relatório vale mais que o traceback
                probe.notes.append(f"exploração interrompida: {type(exc).__name__}: {exc}")
            finally:
                probe.write()
                try:
                    context.close()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    browser.close()
                except Exception:  # noqa: BLE001
                    pass
    except Exception as exc:  # noqa: BLE001 - sem navegador não há captura, mas há relatório
        message = f"{type(exc).__name__}: {exc}"
        if probe is None:
            fallback = {
                "source": "bdi_lending_capture",
                "status": "fail",
                "url": TABLES_URL,
                "captured": [],
                "evidence": [],
                "notes": [f"Playwright não iniciou: {message}"],
            }
            path = out / "bdi-capture.json"
            path.write_text(
                json.dumps(fallback, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps(
                {"out": str(path), "status": "fail", "notes": fallback["notes"]},
                ensure_ascii=False,
                indent=2,
            ))
            return 2
        probe.notes.append(f"navegador encerrou com erro: {message}")

    path = probe.write()
    result = probe.result()
    summary = {
        "out": str(path),
        "status": result["status"],
        "status_reason": result["status_reason"],
        "names": result["names"],
        "captures": len(result["captured"]),
        "observed_table_names": [item["name"] for item in result["observed_table_names"]],
        "evidence_files": len(result["evidence"]),
        "notes": result["notes"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    # Como no `probe_sources.py`, o veredito está no JSON: falha de fonte não é falha do script.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
