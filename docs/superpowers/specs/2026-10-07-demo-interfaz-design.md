# The demo's interface, redesigned. Design, 2026-10-07

Asked for by the owner on 2026-10-07: *"mejora el interfaz para que sea algo más profesional, parece una página de hace 20
años"*. The owner chose, from mockups shown in the browser pane:
- **Scope:** "lines with shape". Each report keeps rendering the lines its command prints, and each line gets the form its
  shape calls for: a heading, a table, a progress bar, a list.
- **Visual direction:** **A**, light and institutional, like a public data portal. No dark mode.
- **Figures:** shown exactly as the command prints them, with no reformatting.

The demo's design ([`2026-10-01-demo-web-design.md`](2026-10-01-demo-web-design.md)) stays in force. This document
changes only how its pages are drawn.

## 1. The rule that does not move

§4.1 of the demo design: *a page never shows a figure that the matching command would not print, and never omits a caveat
or companion the command prints; each page renders the same lines its command prints.* After this change:
- every line the command prints is one element of the page, `class="ln"`, and its text content is **exactly** that line,
  byte for byte, in order;
- separators the design does not show (`·`, `=`, the `libro/` prefix inside that book's card, the brackets of a
  denominator) stay in that text, inside `<span class="oculto">`, which is visually hidden but kept for copy and paste and
  screen readers;
- the page adds no figure. The bar of a ratio line is drawn from the percentage already in that line; it is decoration,
  not a figure. Headings, tile text and help text are fixed copy with no number from the data;
- figures keep the command's text (`2010449.44`, `100.000%`), with tabular numerals. In tables a column is right-aligned, header included,
  when all its cells are figures or ratios (`top1 = 1/2 = 50.000%`); a `-` is a gap and does not decide the column.

## 2. `web/forma.py`: the shapes of a line

A pure module, layer `web/`, with no I/O. `formar(lineas) -> list[Bloque]` reads the lines in order and returns blocks.
Each block holds the lines it covers, each line with its parts. Concatenating a line's parts, in order, gives the line
back; a test checks that for every line.

| Shape (as the commands print it) | Example | Block |
|---|---|---|
| `# …` | `# nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  · tipo sin_animo_lucro` | `titulo` (the entity's header) |
| `## …` | `## concesiones: 26 vigentes · 2010449.44 ayuda_equivalente · …`, `## v_metrica_… [concesiones] (763 filas)` | `seccion`: opens a card |
| `[sangría]etiqueta: num/den = p%  [población]`, also `= sin denominador` and `-/den = sin clave` | cobertura, companions, the ficha's period | `medida`: label, bar, `num/den`, `p%`, population |
| `   por X (N filas)` followed by `   a · b · c` header and rows, with `   … y N filas más` or `   (sin filas)` | ficha, métricas | `tabla`: caption, header, rows, footnote |
| `   a · b · c` without a caption (métricas: the header follows the `##` line) | `   convocante_id · concesiones · …` | `tabla` |
| `grupo:` or `grupo: (ninguna)`, also `grupo [libro]:` | `entidades:`, `compañeras [concesiones]:`, `periodo barrido [concesiones]:` | `grupo`: a subheading; `(ninguna)` is drawn as an empty state |
| `  clave  nombre  (n)` and the other `buscar` rows (two leading spaces, two spaces between fields) | `  nif:Q2866001G  Q2866001G CRUZ ROJA ESPAÑOLA  (3/26)` | `lista`: one row per result |
| `"q": N entidades · N convocantes · …` | buscar's first line | `resumen`: counters as chips |
| `AVISO: …` and the lines that continue it, up to the next shape | métricas | `aviso`: an amber callout |
| `mes: … · p50 … · …` (retrasos) | `2025-01: 41178 concesiones, retraso min 0 · p50 54 · …` | `fila`: the month as a label, the rest as stat items |
| blank line | | separator; it ends the open table or group |
| anything else | | `texto`, keeping its indentation level |

- **Order of the rules.** The first rule that matches wins. The fallback `texto` always matches, so no line can be lost.
- **Indentation.** It is counted in steps of three spaces, as the commands print it, and becomes a nesting level. It is
  never collapsed or re-indented.
- **What does not get a link.** `forma` does not link anything. The NIF links stay in `enlaces.enlazar`, applied to each
  part of a line. No part splits a NIF, because the commands separate their fields with ` · `, `: ` or two spaces, never
  inside a token.
- **Natural persons.** `enlazar` masks nothing. On report pages the NIF of a natural person is printed as the command
  prints it, as plain text with no link (DW-11); that does not change. The masking of natural persons is done only on the
  chat's output (the filters `chat`, `chat_texto` and `celda`) and, below that, in the database for the chat's role
  (DW-22).
- **The bar's colour.** In the shapes where a high share is a problem (cobertura's problem measures and the companions),
  the bar is green below 1%, amber below 10% and red above. In the period lines (`ventanas … barridas`,
  `completitud del sumario`), where 100% is the good value, the colours are inverted. The set of "higher is better" labels
  is a named constant in `forma.py`, with the reason next to it.
- **Neutral bars.** Some measures are neither good nor bad, so their bar has no alarm colour and is drawn in a neutral
  grey. They are the named constant `ETIQUETAS_NEUTRAS` in `forma.py`: `descartes de L0` (BDNS gives more than the window
  asks for, so discarding most of it is the normal intake), and `dinero en lotes compartidos` and `lote con varios
  adjudicatarios` (they say how the BOE lots are built, not that data is missing or wrong). A share of 35% there is not 35%
  of something badly loaded. The percentage is still printed.
- **Grouping the blocks into cards.** The pure module `web/maqueta.py` decides which card each block goes in and which
  measures are drawn together, with no I/O and no Jinja. It never drops, repeats or reorders a block; a test walks the
  cards and gets the input list back, with fixed and random lines.

## 3. The pages

- **The shell (`base.html`):**
  - a white header with the mark `boe-agent` and the line *Ayudas (BDNS) y contratos (BOE) · ene–feb 2025* (fixed copy:
    this demo's period);
  - the navigation: Inicio, Métricas, Cobertura, Retrasos, Ficha, Preguntar;
  - a search box sent to `/buscar`, focused with `/`;
  - a footer saying the copy is read-only.
  
  The CSS is inline, as today; the icons are inline SVG. There are no external fonts, CDNs or libraries, and no HTMX
  (DW-15). The page works at narrow widths: the navigation wraps or scrolls, and tables scroll inside their card.
- **Report pages (`lineas.html`):**
  - the title and a fixed one-line description per page;
  - the page's own form when it has one (buscar, ficha);
  - the blocks of `forma`, in cards.
  
  In cobertura, the lines that start `concesiones/` and `contratos/` go into one card per book.
- **Home (`/`):** a short fixed description of what the demo is, five access tiles (Preguntar, Buscar, Métricas,
  Cobertura, Retrasos; fixed text, no figures), and the period coverage lines that the page already prints, drawn as
  measures.
- **Error pages:** the message as a callout with the status. They still read no data.
- **The chat (`preguntar.html`):**
  - **The input:** a large field with a send button. Three example questions as chips that fill it; they are taken from
    the development slice, from questions the baked gemma4 answers right at the first attempt:
    - p16 *¿Cómo se llama el instrumento de ayuda con más concesiones vigentes?*
    - p14 *¿Cuántos lotes se adjudicaron por procedimiento negociado sin publicidad y cuánto dinero suman?*
    - p25 *¿Cuántos NIF son a la vez beneficiarios de concesiones y adjudicatarios de contratos?*
  - **While waiting:** the button is disabled, and the existing `pensando…` text stays, now with a spinner.
  - **The answer card:**
    - the question;
    - a chip *El modelo* followed by its explanation;
    - the SQL in a `<details>` that is open by default, with a copy button;
    - the table, with numeric columns right-aligned;
    - *más de 200 filas* when there are more;
    - the footer *modelo · intento N · S s*.
  - **The companions:** drawn by `forma` in a *Calidad de los datos* card.
  - **Other outcomes:** the two-books warning, the model's warnings and every non-table outcome (rejected, Postgres error,
    timeout, no answer from the model, invalid output, question too long) become callouts, with the same texts as today.
  - **Masking and links:** unchanged. The filters `chat`, `chat_texto` and `celda` keep their behaviour.
- **JavaScript:** at most about 40 lines, inline, and the page works without them:
  - the pending state on submit;
  - `/` to focus the search box;
  - the example chips;
  - copying the SQL.

## 4. Tests

- **`tests/web/test_forma.py`** (no database):
  - one test per shape of §2, with real lines;
  - the fallback;
  - indentation;
  - the bar's colour in both directions;
  - for every line, the concatenation of its parts equals the line.
- **The extractor:** `tests/web/conftest.py:lineas_del_informe` reads the text of each `.ln` element instead of the
  `<pre class="informe">`. Every existing test that compares a page with its command keeps asserting the same equality.
- **A new invariant over every page** (`/`, `/cobertura`, `/retrasos`, `/metricas`, `/buscar?q=…`, `/ficha?q=…` with one
  key, with several and with none, and an error page): the `.ln` texts equal the command's lines, in order, with none
  missing and none added.
- **Existing tests** that pinned `<pre class="informe">`, `<table>` or the chat's markup are adapted. Each keeps the
  property it was pinning: for example "the chat page without a question has no table", and "a cut cell has no link".
- **Visual check:** screenshots of every page at desktop width and at 390 px, before closing.

## 5. Out of scope

- Dark mode.
- Formatting figures.
- Charts.
- New data on any page.
- Changes to the commands or their lines.
- Changes to the chat flow, the roles or the prompt (the huella stays `3ef39f777eb8`).
- AWS.
