# The demo's interface: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the demo's pages look like a professional public data portal (direction A). Each page keeps rendering exactly
the lines its command prints, now with each line's shape.

**Architecture:** a pure module `web/forma.py` classifies lines into blocks. Jinja macros draw the blocks. A new shell and
a new CSS go in `base.html`, and the chat page is rebuilt. The test extractor reads the text of each `.ln` element.

**Tech Stack:** FastAPI, Jinja2, inline CSS and SVG, at most about 40 lines of plain JS. No new dependency.

## Global Constraints

Copied from [`2026-10-07-demo-interfaz-design.md`](../specs/2026-10-07-demo-interfaz-design.md):
- **§4.1 holds.** Every line the command prints is one element `class="ln"` whose text content is exactly that line, byte
  for byte, in order. A command "line" that contains `\n` is several printed lines (as `conftest.partido` splits it): each
  is its own `.ln`.
- **No figure is added.** The bars come from the `p%` already in the line. Fixed copy (titles, descriptions, tiles) holds
  no number from the data.
- **Figures are not reformatted.**
- **Hidden separators** use `<span class="oculto">` (visually hidden, still in the text content).
- **Links and masking:** `enlaces.enlazar`, applied to each part. The chat's filters `chat`, `chat_texto` and `celda` keep
  their behaviour.
- **No external fonts, CDNs, JS libraries or HTMX** (DW-15). The CSS is inline in `base.html`, through an include of
  `demo.css`.
- **Narrow widths:** the pages work at 390 px. Tables scroll inside their card, and there is no horizontal page scroll.
- **No dark mode, and no change** to commands, lines, chat flow, roles, prompt (huella `3ef39f777eb8`) or migrations.
- **Code style:** Spanish identifiers and comments in the repo's style; `def`, not `async`; AGENTS.md applies.
- **Commits:** `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit`, a Spanish
  message `Demo, interfaz, tarea N: …`, and the trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Tests:** `PYTHONDONTWRITEBYTECODE=1 uv run pytest <paths> -q`, in the foreground, timeout 600000. The web tests use
  testcontainers. Never touch 5433, and never write to 5434.

---

### Task 1: `web/forma.py`, the shapes of a line

**Files:**
- Create: `src/boe_agent/web/forma.py`
- Test: `tests/web/test_forma.py`

**Interfaces (produce exactly these):**

```python
@dataclass(frozen=True)
class Parte:
    texto: str          # exact substring of the line
    papel: str          # e.g. "etiqueta", "valor", "num", "sep" (hidden), "pct", "poblacion", "celda", "clave", ...

@dataclass(frozen=True)
class Linea:
    texto: str                    # the printed line, exactly
    partes: tuple[Parte, ...]     # "".join(p.texto for p in partes) == texto
    nivel: int                    # leading spaces // 3 (buscar rows: 2 spaces -> nivel 1)

@dataclass(frozen=True)
class Bloque:
    tipo: str                     # "titulo" | "seccion" | "medida" | "tabla" | "grupo" | "lista" | "resumen" | "aviso" | "fila" | "texto" | "vacio"
    lineas: tuple[Linea, ...]     # the lines this block covers, in order
    # tipo-specific, all derived from the lines' text:
    #   medida: pct: float | None, sentido: "bajo_es_bueno" | "alto_es_bueno", libro: str | None
    #   tabla:  cabecera: Linea | None, filas: tuple[Linea, ...], leyenda: Linea | None, pie: Linea | None
    #   grupo:  vacio: bool
    extra: dict

def formar(lineas: Iterable[str]) -> list[Bloque]: ...
def todas_las_lineas(bloques) -> list[str]: ...   # every Linea.texto in order (the invariant helper)
def libro_de(bloque) -> str | None: ...           # "concesiones" / "contratos" for cobertura's grouping
```

- Split each input element on `"\n"` first.
- Apply the rules of design §2 **in that order**. The first match wins; `texto` is the fallback.
- **`medida` regex,** in the spirit of
  `^(?P<sangria> *)(?P<etiqueta>.+?): (?P<num>[^ ]+)/(?P<den>[^ ]+) = (?P<pct>[0-9.]+%|sin denominador|sin clave)(?P<resto>  \[.*\])?$`.
  Also accept the `-/den = sin clave` form. `pct` is a float, or `None` for the textual ones.
- **`sentido`:** `alto_es_bueno` when the label contains `ventanas del mes barridas` or `completitud del sumario`, as a
  named tuple constant with a comment saying why; `bajo_es_bueno` otherwise.
- **`libro`:** the text before the first `/` of the label, when it is `concesiones` or `contratos`.
- **Tables:**
  - A `   a · b · c` line at nivel ≥ 1 starts or continues a table.
  - The first `·` line after a `seccion`, or after a caption `   por … (N filas)`, is the header.
  - `   … y N filas más` is the table's `pie`, and `   (sin filas)` is an empty table.
  - Split cells on `" · "`; the separators are `Parte(papel="sep")`.
  - Métricas cells like `top1 = 28223.34/28223.34 = 100.000%` stay one cell.
- **A blank line** is a `vacio` block (drawn as spacing). It closes the open table or group.

**Steps:**
- [ ] Write `tests/web/test_forma.py`:
  - **One test per shape,** using the real lines quoted in design §2: titulo, seccion, medida (each `pct` form), a ficha
    table with its caption, header, rows and footnote, a métricas table, a `grupo` with `(ninguna)`, the `lista` rows of
    every buscar corpus including the `—  … sin ficha` rows, `resumen`, a multi-line `aviso`, the retrasos `fila`, and
    blank lines.
  - **Fallback:** an unknown line becomes `texto`.
  - **Indentation:** the nesting level.
  - **`sentido`:** both directions.
  - **A property test:** over the real lines of all pages, `todas_las_lineas(formar(x)) == partido(x)`, and each `Linea`'s
    parts join to its text. Use the sample files described below.
- [ ] **Sample lines:** take them from the testcontainer seed in a db-marked test: run the line builders
  (`cobertura.lineas`, `metricas.lineas_informe`, `buscar.lineas_busqueda`, `ficha.lineas_salida`,
  `retrasos.lineas_retrasos`) on the seed of `tests/web/conftest.py`. The unit tests use short inline literals of each
  shape, written in the style of design §2's examples. Never commit lines copied from the 5433/5434 data.
- [ ] Implement `forma.py`. Make it pure: no I/O, no Jinja, no `enlaces`.
- [ ] Run `tests/web/test_forma.py`, then the red checks:
  - make the fallback drop a line: the property test must fail;
  - make a part's text not equal its slice: the join test must fail.
  
  Record both.
- [ ] Commit: `Demo, interfaz, tarea 1: web/forma.py clasifica cada línea por su forma (título, sección, medida, tabla, grupo, lista, resumen, aviso, fila, texto) sin perder ni cambiar ninguna`.

### Task 2: the shell, the CSS and the report pages

**Files:**
- Modify:
  - `src/boe_agent/web/plantillas/base.html`
  - `src/boe_agent/web/plantillas/demo.css`
  - `src/boe_agent/web/plantillas/lineas.html`
  - `src/boe_agent/web/app.py` (only `pagina()`'s context: the blocks, a page key for the fixed description, the active
    nav item; no route logic changes)
- Create: `src/boe_agent/web/plantillas/bloques.html` (Jinja macros, one per block type)
- Modify tests: `tests/web/conftest.py` (`lineas_de` reads the `.ln` texts, via `html.parser` from the standard library,
  not regex over nested tags), `tests/web/test_paginas.py`, `tests/web/test_app.py` where they pin markup
- Test: a new invariant test in `tests/web/test_paginas.py` over every page listed in design §4

**The visual reference** is direction A of the mockup: `/Users/autobot/Desktop/projects/boe-agent/.claude/maquetas/index.html`.
Read it. Its first two frames are the target, including:
- the colour tokens (`--tinta #0f172a`, `--suave #475569`, `--tenue #94a3b8`, `--linea #e2e8f0`, `--fondo #f8fafc`,
  `--papel #fff`, `--acento #1e40af`, `--acento-suave #eff6ff`, ok `#047857`, warning `#b45309`, bad `#dc2626`);
- 14 px cards, 60 px header, 1180 px content width;
- the system font stack;
- the measure row grid `1fr 180px 120px 70px`, with 6 px bars;
- the table header style.

Turn its classes into a real stylesheet with CSS custom properties on `:root`, and add the narrow-width rules (stack the
measure grid, wrap the nav).

**Steps:**
- [ ] Update `conftest.lineas_de` first. The existing page tests must fail against the old markup (red), then pass after
  the templates change.
- [ ] Write the invariant test over every page: `lineas_de(html) == partido(command lines)`.
- [ ] Implement the shell:
  - the header with the mark, subtitle, nav (active item highlighted) and the search form `/buscar` with `name="q"`;
  - the footer;
  - the inline SVG icons.
- [ ] Implement `bloques.html`.
  - Each `Linea` renders as one element `class="ln"` (a `<tr>` for table rows, a `<div>` for the others), whose children
    are its parts. A part is `<span class="oculto">` when `papel == "sep"`; otherwise it gets a class from its `papel`.
    Every part's text goes through `enlazar(sin_enlace)`.
  - Tables go inside `<div class="tabla-desliza">`. Numeric cells (the regex `^-?[0-9][0-9.,]*%?$`) get `class="num"`.
- [ ] Page by page:
  - **cobertura:** two cards by `libro_de`;
  - **inicio:** the fixed description, the five tiles, and the period measures;
  - **métricas:** one card per `seccion`;
  - **buscar** and **ficha:** their form, then the blocks;
  - **retrasos:** the `fila` blocks as rows of stat items;
  - **error pages:** a callout.
- [ ] Run `tests/web` (all of it) and `tests/comandos`.
- [ ] Commit: `Demo, interfaz, tarea 2: el marco nuevo (cabecera, navegación, buscador, pie), la hoja de estilo de la dirección A y las páginas de informe pintadas por bloques; cada línea sigue siendo un elemento con su texto exacto`.

### Task 3: the chat page

**Files:**
- Modify:
  - `src/boe_agent/web/plantillas/preguntar.html`
  - `src/boe_agent/web/app.py` (pass the companions as blocks and the three example questions; a constant
    `EJEMPLOS_DE_PREGUNTA` with the exact texts of p16, p14 and p25 from design §3)
- Modify tests: `tests/web/test_preguntar.py`, where it pins markup

**Steps:**
- [ ] Build the layout of design §3, *the chat*:
  - the input;
  - the example chips (`<button type="button" data-pregunta="…">`; the JS fills the input and submits);
  - the pending state;
  - the answer card: the question, the *El modelo* chip with the explanation, the SQL `<details open>` with a copy
    button, the table in `.tabla-desliza` with numeric cells right-aligned, `más de 200 filas`, and the footer
    `modelo · intento N · S s`;
  - the companions through `bloques.html` in a *Calidad de los datos* card;
  - every warning and non-table outcome as callouts, with today's texts.
- [ ] Keep every filter exactly where it applies today:
  - `chat_texto` for the SQL, errors and warnings;
  - `chat` for the explanation;
  - `celda` for cells.
- [ ] Keep `id="pensando"` and the text `pensando…`.
- [ ] Inline JS, at most about 40 lines; the page must work without it:
  - the pending state;
  - `/` focuses the header search, unless typing in an input;
  - the chips;
  - copying the SQL with `navigator.clipboard`.
- [ ] Adapt `tests/web/test_preguntar.py`. Each pin keeps its property:
  - no table without a question;
  - the cut cell has no link;
  - masking in the SQL `pre` (the SQL block keeps a stable class, `informe-sql`);
  - the two-books warning;
  - the long-question message.
- [ ] Run `tests/web tests/pregunta tests/comandos`.
- [ ] Commit: `Demo, interfaz, tarea 3: el chat como tarjeta de respuesta (pregunta, explicación del modelo, SQL plegable con copia, tabla, pie), preguntas de ejemplo y la calidad de los datos por bloques`.

### Task 4 (controller): visual check

- Restart the demo, then take screenshots of every page at desktop width and at 390 px: `/`, `/cobertura`, `/retrasos`,
  `/metricas`, `/buscar?q=cruz roja`, `/ficha?q=Q2866001G`, `/ficha?q=madrid`, a chat answer, a chat error.
- Fix what looks wrong.
- Then the whole-branch review, the full suite in four parts, PROGRESS, and the merge.
