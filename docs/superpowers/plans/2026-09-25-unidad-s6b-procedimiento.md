# Unit S6b — "The award procedure on `contrato`" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Store the award procedure and the contract type of every BOE award on `contrato`, tell a parser change apart from a source correction when re-projecting, and serve the procedure mix as `v_metrica_procedimiento` instead of P7's `no computable:` line.

**Architecture:**
- One migration, `0026_procedimiento.sql`. Task 1 writes its first half: four nullable text columns on `contrato`, each `NULL` or not empty. Task 3 appends the second half: `v_adjudicacion` re-created with the four columns at the end, one more `v_cobertura` row, and the new metric view. Task 4 changes that `v_cobertura`'s pending-quarantine counts to count announcements, not rows (§7, the controller's ruling).
- The parser reads `<analisis>/<procedimiento>` and `<analisis>/<tipo>` from the XML tree it already builds. The four fields enter `Contrato` and `fila_hash`, and `PARSER_VERSION` becomes `anuncios_l1/4`.
- `guardar_contrato` learns a fourth outcome, `reparseado`. The rule: the hash changed, but the L0 bytes being parsed were already stored when the current version was written. `proyeccion_boe` counts and prints `reparseados`.
- `comandos/metricas.py` prints the eighth view and drops the `mezcla de procedimientos` absence.

**Tech Stack:** Python 3.12 via `uv`, PostgreSQL 16, pytest with testcontainers (`db` marker), text bindings through `tests/apoyo/migracion_texto.py`, pytest-bdd.

**Spec:** [`docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md`](../specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md). The approval header settles all of §6, and §7 binds the build. Precedents: S7 (`0013`, `PROGRESS.md` §21), P7 (`0019`, §27), S8b (`0023`, §30) and P7b (`0025`, §33).

## Global Constraints

- **Workspace.** Work only in the worktree `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/s6b`, on branch `s6b-procedimiento`. Never `cd` to the main checkout or into another worktree. Run `uv sync --extra dev --python 3.12` once; `uv run` would otherwise build the venv on 3.13 (`PROGRESS.md` §30). Run everything with `uv run …`.
- **Git.**
  - Commit with `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit`.
  - `git add` explicit paths only, never `-A` or `.`.
  - Write messages in Spanish, like the repo's history, with the subject `S6b, tarea N: …`. Every message ends with exactly the line `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
  - No `--no-verify`, no push.
  - Never `git stash`: the stash stack is shared with other sessions. If you must set work aside, make a temporary WIP commit.
- **No network.** No live BDNS or BOE request, ever: no `barrido*`, `recogida_boe`, `ingesta_de_un_dia`, `conciliacion` or `-m red`.
- **5433 is read-only.** Never write to the dev database on port 5433. Never apply a migration there, and never run a writing command against it: every `proyeccion*`, `entidades`, `organos` and `convocantes` applies pending migrations first and would freeze `0026`. The only contact allowed is Task 6 Step 1: a `read_only` psycopg connection running the SELECTs listed there. Migrations are applied only by the test suite, into its own throwaway testcontainers databases.
- **Frozen migrations.** Never edit `migraciones/0001`–`0025`: they are applied and checksummed on 5433. `0026` is new in this branch, unapplied everywhere, and Tasks 3 and 4 extend it. `0027` is reserved for unit P5b, so do not create it.
- **Language.** Code, identifiers, comments and test docstrings are in Spanish. Docstrings carry a `Por qué:` paragraph where the reason isn't obvious, as the neighbouring code does. Docs (`PROGRESS.md`, specs) are in English.
- **Tests first.** Write the failing test and run it to see it fail for the stated reason; then implement.
  - `db` tests need Docker. Run them with `-rs`: a skipped `db` test is not a pass.
  - Every load-bearing test gets **one mutation check**, listed in its task. Apply mutations with Python, never `sed -i`: macOS BSD `sed -i` can no-op silently.
  - Before mutating, copy the file to `$TMPDIR`; restore it afterwards with `cp` and prove the restore with `cmp`.
  - Never `git checkout --` a file that holds uncommitted work.

  The mutation recipe, reused by every task:

  ```bash
  cp FICHERO "$TMPDIR/s6b_copia"
  uv run python - FICHERO 'TEXTO VIEJO' 'TEXTO NUEVO' <<'EOF'
  import sys, pathlib
  f, viejo, nuevo = sys.argv[1:4]
  p = pathlib.Path(f); t = p.read_text(encoding="utf-8")
  n = t.count(viejo)
  if n != 1:
      sys.exit(f"{viejo!r} aparece {n} veces en {f}: la mutación NO se ha aplicado")
  p.write_text(t.replace(viejo, nuevo, 1), encoding="utf-8")
  print("mutado", f)
  EOF
  uv run pytest -q -rs <el test>        # debe FALLAR
  cp "$TMPDIR/s6b_copia" FICHERO && cmp FICHERO "$TMPDIR/s6b_copia" && echo restaurado
  ```
- **The full suite runs in the foreground.** Never background it and poll with an `until tail … | grep passed` loop: the harness appends `[exited with code N]` as the last line, so such a loop never ends. The whole suite takes about 8.5 minutes, close to the tool's 10-minute cap, so run it as two foreground calls with `timeout: 600000` and add the counts:
  - `uv run pytest -q tests/db 2>&1 | tail -3`
  - `uv run pytest -q --ignore=tests/db 2>&1 | tail -3`
- **Suite baseline** at the branch point: **2,948 passed, 11 deselected, 1 xfailed** (`PROGRESS.md` header).
- **Names, verbatim.**
  - Migration file: `migraciones/0026_procedimiento.sql`.
  - Columns and `Contrato` fields, in this order: `procedimiento_codigo`, `procedimiento_raw`, `tipo_contrato_codigo`, `tipo_contrato_raw`.
  - CHECKs: `contrato_<columna>_no_vacio`.
  - Parser version: `anuncios_l1/4`.
  - Outcome: `reparseado`, constant `CONTRATO_REPARSEADO`; counter `reparseados`.
  - View: `v_metrica_procedimiento`, with columns `libro, procedimiento_codigo, procedimientos_raw, anuncios, lotes, euros, euros_sin_clave`.
  - `v_cobertura` figure: `lote sin procedimiento`, population `lotes vigentes (filas vigentes de contrato)`.
  - Never name a count or denominator "contratos" in the new view (§7).

---

### Task 1: The four columns, from the XML to `contrato`

The parser, `0026`'s columns and the store change in one task. Once `Contrato` gains fields, decision 16's parser-side closed set must widen. `test_contratos_esquema.py` derives the table's expected columns from that set, so it goes red until `0026` exists: neither half can be green without the other.

**Files:**
- Modify: `src/boe_agent/parseo/anuncios.py`
- Create: `migraciones/0026_procedimiento.sql` (first half)
- Modify: `src/boe_agent/db/contratos.py` (`_CHECKS_DE_LA_FUENTE`, the `INSERT`)
- Modify: `tests/parseo/test_anuncios.py`
- Modify: `tests/db/test_contratos_esquema.py`
- Modify: `tests/db/test_contratos.py` (`_contrato` base, the `anuncios_l1/4` monkeypatch at ~line 320, a new class, the fixture test)
- Modify: `docs/superpowers/specs/storage/00-decisions.md` (a dated note on decision 16)

**Interfaces:**
- Produces:
  - `Contrato` fields in order: `documento_id, lote, adjudicatario_raw, nif_adjudicatario, importe_adjudicacion, nif_organo, organo_raw, nuts_organo, departamento_codigo, departamento_raw, procedimiento_codigo, procedimiento_raw, tipo_contrato_codigo, tipo_contrato_raw, fila_hash`, all four new ones `str | None`.
  - `anuncios.PARSER_VERSION == "anuncios_l1/4"`.
  - `anuncios._fila_hash(campos: tuple) -> str`, unchanged. Task 2's test calls it over the first ten fields to rebuild an `/3` hash.
  - `tests.db.test_contratos_esquema.COLUMNAS_DEL_PROCEDIMIENTO`.

- [ ] **Step 1: Write the failing parser tests** (`tests/parseo/test_anuncios.py`)

Add `from collections import Counter` to the imports. Replace `CAMPOS_DE_L1` and its comment block with:

```python
#: Lo único que L1 lleva de un anuncio, **enumerado y cerrado**.
#:
#: La decisión 16 (`specs/storage/00-decisions.md`) se llama *«winners and
#: final amounts only»* y nombra lo que se descarta: `valor_oferta_mayor_coste`,
#: `valor_oferta_menor_coste`, `numero_ofertas_recibidas` y
#: `numero_ofertas_pymes`. El propietario la reafirmó el 2026-09-17 en sus
#: propios términos: *«sólo el ganador final o las asignaciones consolidadas;
#: saber a cuánto y a quién se asigna el dinero, no cómo evolucionan las
#: pujas»*.
#:
#: Se escribe como lista blanca y no como lista negra porque una lista negra
#: sólo prohíbe los nombres que alguien previó. `ofertas_pymes` no lleva
#: *mayor*, ni *menor*, ni se llama *importe*, y la versión anterior de este
#: test lo habría dejado entrar.
#:
#: *2026-09-25, S6b:* crece en exactamente cuatro nombres, el procedimiento y el
#: tipo de contrato (código y texto). Describen cómo contrató el comprador, no
#: a los licitadores: nota fechada en `00-decisions.md`, decisión 16.
CAMPOS_DE_L1 = (
    "documento_id",
    "lote",
    "adjudicatario_raw",
    "nif_adjudicatario",
    "importe_adjudicacion",
    "nif_organo",
    "organo_raw",
    "nuts_organo",
    "departamento_codigo",
    "departamento_raw",
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
    "fila_hash",
)
```

In `TestL1NoLlevaNadaDeLaPuja.test_la_version_del_parser_esta_fijada`, change the literal to `"anuncios_l1/4"`. Add one sentence to its comment: `El /4 (S6b) llegó con el procedimiento y el tipo de contrato en la tupla hasheada.`

Append to `TestLaVersionDelParserSeMueveCuandoLoQueProduceCambia`:

```python
    def test_la_version_no_es_la_de_s7(self):
        # S6b: cuatro campos más en la tupla hasheada. Sin mover la versión, la
        # re-proyección de cada contrato vigente sería indistinguible de una
        # corrección del BOE.
        assert anuncios.PARSER_VERSION != "anuncios_l1/3"
```

Append two classes at the end of the file:

```python
class TestElProcedimientoYElTipoSalenDelAnalisis:
    """S6b. El procedimiento de adjudicación y el tipo de contrato están en el
    bloque `<analisis>` de los metadatos, con código y texto. Cada cifra sale
    del fichero que el test nombra."""

    def test_el_negociado_sin_publicidad_sale_con_su_codigo_y_su_texto(self):
        # BOE-B-2025-8995: `<procedimiento codigo="3">Negociado sin publicidad`,
        # `<tipo codigo="2">Servicios`.
        salida = parsear(_anuncio("BOE-B-2025-8995"), "BOE-B-2025-8995")
        assert [
            (c.procedimiento_codigo, c.procedimiento_raw,
             c.tipo_contrato_codigo, c.tipo_contrato_raw)
            for c in salida
        ] == [("3", "Negociado sin publicidad", "2", "Servicios")]

    def test_un_codigo_vacio_es_none_y_nunca_la_cadena_vacia(self):
        # BOE-B-2025-8987 publica `<procedimiento codigo=""/>`: ni código ni
        # texto. `0026` rechaza `''`.
        (contrato,) = parsear(_anuncio("BOE-B-2025-8987"), "BOE-B-2025-8987")
        assert contrato.procedimiento_codigo is None
        assert contrato.procedimiento_raw is None
        # El tipo del mismo anuncio sí está.
        assert (contrato.tipo_contrato_codigo, contrato.tipo_contrato_raw) == (
            "2", "Servicios",
        )

    def test_cada_lote_lleva_el_procedimiento_de_su_anuncio(self):
        # El procedimiento es del anuncio y la fila es del lote: los dos lotes
        # de BOE-B-2025-8986 lo repiten.
        salida = parsear(_anuncio("BOE-B-2025-8986"), "BOE-B-2025-8986")
        assert {(c.lote, c.procedimiento_codigo, c.procedimiento_raw) for c in salida} == {
            ("1", "1", "Abierto"),
            ("2", "1", "Abierto"),
        }

    def test_la_fixtura_entera(self):
        # Medido el 2026-09-25 sobre las 30 filas que dan las 29 formalizaciones.
        procedimientos, tipos = Counter(), Counter()
        for identificador, texto in _todas():
            try:
                salida = parsear(texto, identificador)
            except NoEsUnaFormalizacion:
                continue
            for c in salida:
                procedimientos[c.procedimiento_codigo] += 1
                tipos[(c.tipo_contrato_codigo, c.tipo_contrato_raw)] += 1
        assert procedimientos == {"1": 24, "3": 3, None: 3}
        assert tipos == {
            ("2", "Servicios"): 23, ("1", "Suministros"): 6, ("3", "Obras"): 1,
        }

    def test_se_lee_del_bloque_analisis_y_de_ningun_otro_sitio(self):
        # Sin `<analisis>` los cuatro son `None` y el anuncio NO se cuarentena:
        # un procedimiento ausente es un dato legítimo, como un comprador
        # ausente (`0013` (b)).
        texto = (
            _anuncio("BOE-B-2025-8995")
            .replace("<analisis>", "<otro>")
            .replace("</analisis>", "</otro>")
        )
        salida = parsear(texto, "BOE-B-2025-8995")
        assert isinstance(salida, list), salida
        assert [
            (c.procedimiento_codigo, c.procedimiento_raw,
             c.tipo_contrato_codigo, c.tipo_contrato_raw)
            for c in salida
        ] == [(None, None, None, None)]


class TestElProcedimientoEntraEnFilaHash:
    """Los mismos bytes con otro procedimiento son otro contrato: `fila_hash`
    cubre los cuatro campos (S6b). Sin eso, una corrección del procedimiento
    por la fuente pasaría por `sin_cambios` y se quedaría fuera de L1."""

    PROCEDIMIENTO = '<procedimiento codigo="1">Abierto</procedimiento>'
    TIPO = '<tipo codigo="2">Servicios</tipo>'

    def _par(self, viejo: str, nuevo: str) -> tuple[Contrato, Contrato]:
        texto = _anuncio("BOE-B-2025-8960")
        assert texto.count(viejo) == 1, viejo
        (antes,) = parsear(texto, "BOE-B-2025-8960")
        (despues,) = parsear(texto.replace(viejo, nuevo), "BOE-B-2025-8960")
        return antes, despues

    def test_cambiar_solo_el_procedimiento_mueve_el_hash(self):
        antes, despues = self._par(
            self.PROCEDIMIENTO,
            '<procedimiento codigo="3">Negociado sin publicidad</procedimiento>',
        )
        assert (despues.procedimiento_codigo, despues.procedimiento_raw) == (
            "3", "Negociado sin publicidad",
        )
        # Nada más se ha movido...
        vaciar = dict(procedimiento_codigo=None, procedimiento_raw=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        # ...y el hash sí.
        assert antes.fila_hash != despues.fila_hash

    def test_cambiar_solo_el_tipo_mueve_el_hash(self):
        antes, despues = self._par(self.TIPO, '<tipo codigo="1">Suministros</tipo>')
        vaciar = dict(tipo_contrato_codigo=None, tipo_contrato_raw=None, fila_hash="")
        assert antes._replace(**vaciar) == despues._replace(**vaciar)
        assert antes.fila_hash != despues.fila_hash
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q tests/parseo/test_anuncios.py`
Expected: FAIL. `test_el_conjunto_de_campos_esta_cerrado` fails on the tuple, the version tests on the literal, and the new classes with `AttributeError: 'Contrato' object has no attribute 'procedimiento_codigo'`.

- [ ] **Step 3: Implement the parser** (`src/boe_agent/parseo/anuncios.py`)

(a) In the module docstring's `Invariantes:` list, after the decision-16 bullet, add:

```
- El procedimiento de adjudicación y el tipo de contrato salen del bloque
  `<analisis>` de los metadatos (S6b), código y texto tal y como se
  publican, sin mapear. Un `codigo=""` es `None`. No son datos de la puja:
  describen cómo contrató el comprador (decisión 16, nota del 2026-09-25).
```

(b) Replace the `PARSER_VERSION` comment and value with:

```python
#: Versiona lo que produce este módulo a partir de bytes idénticos: sube
#: cuando cambia el cálculo de `fila_hash`, para que una fila reprocesada
#: con el mismo contenido no se lea como "modificada" sin motivo. `/4` (S6b,
#: 2026-09-25): el procedimiento y el tipo de contrato entran en la tupla.
PARSER_VERSION = "anuncios_l1/4"
```

(c) After `CAMPO_NUTS = "NUTS"`, add:

```python
#: Los dos elementos de `<analisis>` que se guardan (S6b), como rutas del
#: árbol XML. Se leen del árbol y no con una expresión regular: están en los
#: metadatos, fuera del texto libre, y `parsear` ya construye el árbol para
#: validar el documento. La ruta empieza en `analisis/` a propósito: un
#: `<tipo>` o un `<procedimiento>` en otro sitio no es éste.
ELEMENTO_PROCEDIMIENTO = "analisis/procedimiento"
ELEMENTO_TIPO = "analisis/tipo"
```

(d) In `Contrato`, insert after `departamento_raw: str | None`:

```python
    procedimiento_codigo: str | None
    procedimiento_raw: str | None
    tipo_contrato_codigo: str | None
    tipo_contrato_raw: str | None
```

Add a sentence to the class docstring: `El procedimiento y el tipo de contrato (S6b) son del anuncio y se repiten en cada lote.`

(e) After `_poder_adjudicador`, add:

```python
def _codigo_y_texto(raiz: ET.Element, ruta: str) -> tuple[str | None, str | None]:
    """`(codigo, texto)` del elemento de `<analisis>` en `ruta`, o
    `(None, None)` si el anuncio no lo trae.

    Cada mitad que la fuente dejó vacía vale `None`, nunca `""`: la fuente
    escribe `<procedimiento codigo=""/>` cuando no da procedimiento (3 de 29
    formalizaciones de la fixtura), y `0026` rechaza la cadena vacía. El
    código se recorta de espacios; el texto no, porque `*_raw` es lo que se
    publicó.

    Por qué no se mapea el código a una lista cerrada: un día y tres códigos
    no enseñan el vocabulario (decisión 4 del dueño, diseño S6b §6)."""
    elemento = raiz.find(ruta)
    if elemento is None:
        return None, None
    codigo = (elemento.get("codigo") or "").strip() or None
    return codigo, elemento.text or None
```

(f) In `parsear`, keep the tree. Replace

```python
    try:
        ET.fromstring(texto)
```

with

```python
    try:
        raiz = ET.fromstring(texto)
```

Then replace

```python
    comprador = _poder_adjudicador(texto)
```

with

```python
    comprador = _poder_adjudicador(texto)
    analisis = (
        *_codigo_y_texto(raiz, ELEMENTO_PROCEDIMIENTO),
        *_codigo_y_texto(raiz, ELEMENTO_TIPO),
    )
```

and replace

```python
        campos = (documento_id, lote, nombre, nif, importe, *comprador)
```

with

```python
        campos = (documento_id, lote, nombre, nif, importe, *comprador, *analisis)
```

- [ ] **Step 4: Run the parser tests**

Run: `uv run pytest -q tests/parseo/test_anuncios.py tests/bdd/test_bdd_unidad_8.py`
Expected: PASS.

- [ ] **Step 5: Write the failing schema and store tests**

In `tests/db/test_contratos_esquema.py`:

(a) After `COLUMNAS_DEL_COMPRADOR`, add:

```python
#: Las cuatro columnas que `0026` añade a `contrato` (S6b), en el orden del ALTER.
COLUMNAS_DEL_PROCEDIMIENTO = (
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
)
```

(b) In `_fila`, add the four keys to the defaults, each `None`, after `"departamento_raw": None,`. Extend the `INSERT` column list with `, procedimiento_codigo, procedimiento_raw, tipo_contrato_codigo, tipo_contrato_raw` and the `VALUES` with `, %(procedimiento_codigo)s, %(procedimiento_raw)s, %(tipo_contrato_codigo)s, %(tipo_contrato_raw)s`, keeping both lists in the same order.

(c) Replace the body of `test_el_conjunto_de_columnas_esta_cerrado` with:

```python
        # El ORDEN físico de la tabla no puede ser el de `CAMPOS_DE_L1`:
        # `0013` y `0026` añaden columnas con `ALTER TABLE ... ADD COLUMN`, y
        # Postgres siempre añade al final, aunque `Contrato._fields` las
        # intercale antes de `fila_hash`. Aun así el orden se DERIVA de la
        # única fuente y no se copia: los campos originales en el orden de
        # `CAMPOS_DE_L1`, las columnas de auditoría, los cinco del comprador
        # en el orden de `0013` y los cuatro del procedimiento en el de `0026`.
        # *2026-09-25, S6b:* la tabla crece en exactamente esos cuatro.
        auditoria = ["valid_from", "valid_to", "ingested_at", "source_url", "parser_version"]
        anadidas = COLUMNAS_DEL_COMPRADOR + COLUMNAS_DEL_PROCEDIMIENTO
        originales = [c for c in CAMPOS_DE_L1 if c not in anadidas]
        assert set(anadidas) <= set(CAMPOS_DE_L1)
        assert self._columnas(conn, "contrato") == [
            "version_id",
            *originales,
            *auditoria,
            *COLUMNAS_DEL_COMPRADOR,
            *COLUMNAS_DEL_PROCEDIMIENTO,
        ]
```

(d) After `class TestLasColumnasDelComprador`, add:

```python
class TestLasColumnasDelProcedimiento:
    """Las cuatro columnas nullables que `0026` añade (S6b). La regla I1 de
    `0007` en la forma de `0013`: `NULL` es "la fuente no lo publicó",
    `''` no significa nada. Y ninguna CHECK sobre qué códigos existen
    (decisión 4 del dueño): el vocabulario no se conoce todavía."""

    @pytest.mark.parametrize("columna", COLUMNAS_DEL_PROCEDIMIENTO)
    def test_la_columna_vacia_se_rechaza_por_nombre(self, conn, columna):
        with pytest.raises(psycopg.errors.CheckViolation) as exc:
            _fila(conn, **{columna: ""})
        assert exc.value.diag.constraint_name == f"contrato_{columna}_no_vacio"

    @pytest.mark.parametrize("columna", COLUMNAS_DEL_PROCEDIMIENTO)
    def test_la_columna_ausente_de_verdad_sigue_entrando(self, conn, columna):
        _fila(conn, **{columna: None})

    def test_un_codigo_que_nadie_ha_visto_entra(self, conn):
        # Un día, tres códigos: cerrar el conjunto en un fichero que se
        # congela sería la apuesta que `0013` (c) ya rechazó.
        _fila(
            conn,
            procedimiento_codigo="99", procedimiento_raw="Un procedimiento nuevo",
            tipo_contrato_codigo="99", tipo_contrato_raw="Un tipo nuevo",
        )
```

In `tests/db/test_contratos.py`:

(e) In `_contrato`'s `base`, add after `"departamento_raw": "MINISTERIO DE HACIENDA",`:

```python
        "procedimiento_codigo": "1",
        "procedimiento_raw": "Abierto",
        "tipo_contrato_codigo": "1",
        "tipo_contrato_raw": "Suministros",
```

(f) In `test_otra_version_del_parser_sobre_el_mismo_anuncio_deja_su_propia_anotacion`, change `"anuncios_l1/4"` to `"anuncios_l1/5"`. `/4` is now the real version, so patching to it would be a no-op and the test would read a replay.

(g) After `class TestElCompradorLlegaAL1`, add:

```python
class TestElProcedimientoLlegaAL1:
    """`0026` le da cuatro columnas al procedimiento y al tipo de contrato
    (S6b): que viajen tal cual y que su ausencia se guarde como `NULL`."""

    def _cuatro(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT procedimiento_codigo, procedimiento_raw,"
                " tipo_contrato_codigo, tipo_contrato_raw FROM contrato"
            )
            return cur.fetchone()

    def test_las_cuatro_columnas_guardan_lo_que_el_parser_saco(self, conn):
        _guardar(conn)
        assert self._cuatro(conn) == ("1", "Abierto", "1", "Suministros")

    def test_un_anuncio_sin_procedimiento_se_guarda_con_nulos(self, conn):
        _guardar(conn, procedimiento_codigo=None, procedimiento_raw=None)
        assert self._cuatro(conn) == (None, None, "1", "Suministros")
```

(h) At the end of `TestLaFixturaEnteraEntra.test_los_30_contratos_de_la_fixtura_se_guardan`, after `assert guardados == 30`, add:

```python
        # S6b: el `codigo=""` de tres anuncios llega como NULL, nunca `''`
        # (la CHECK lo habría rechazado arriba).
        with conn.cursor() as cur:
            cur.execute(
                "SELECT procedimiento_codigo, count(*) FROM contrato"
                " GROUP BY 1 ORDER BY 1"
            )
            assert cur.fetchall() == [("1", 24), ("3", 3), (None, 3)]
```

- [ ] **Step 6: Run them and see them fail**

Run: `uv run pytest -q -rs tests/db/test_contratos_esquema.py tests/db/test_contratos.py`
Expected: FAIL. The closed set fails, the `_fila` inserts fail with `UndefinedColumn: column "procedimiento_codigo" of relation "contrato" does not exist`, and the `TestElProcedimientoLlegaAL1` reads fail the same way.

- [ ] **Step 7: Write `0026`'s first half**

Create `migraciones/0026_procedimiento.sql` with exactly this content:

```sql
-- 0026_procedimiento.sql -- el procedimiento de adjudicación y el tipo de
-- contrato en `contrato` (unidad S6b), y la mezcla de procedimientos que P7
-- imprimía como `no computable:`.
--
-- Diseño (aprobado por el dueño el 2026-09-25, `PROGRESS.md` §35, decisión 4):
-- `docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md`.
--
-- ## (a) De dónde salen, medido
--
-- Todo anuncio del BOE guardado trae un bloque `<analisis>` en sus metadatos
-- con `<tipo codigo>` y `<procedimiento codigo>`; un procedimiento que la
-- fuente no da se escribe `<procedimiento codigo=""/>`. Dos poblaciones, y
-- ninguna cifra de una se presenta como de la otra:
--
--   5433, sólo lectura, 2026-09-25: los 18 anuncios del 2025-01-15.
--     Procedimiento: `1 Abierto` 15, `3 Negociado sin publicidad` 1, vacío 2.
--     Tipo: `2 Servicios` 11, `1 Suministros` 6, `3 Obras` 1.
--   La fixtura, 47 XML de `tests/fixtures/boe/anuncios/`: 29
--     formalizaciones producen 30 filas de `contrato`. Procedimiento por
--     fila: `1` 24, `3` 3, vacío 3. Tipo por fila: `2` 23, `1` 6, `3` 1.
--
-- Un día y 3 códigos son una anécdota, no un vocabulario.
--
-- ## (b) Por qué no son datos de la puja (decisión 16)
--
-- La decisión 16 guarda ganadores e importes finales y deja fuera lo que
-- describe a los licitadores: ofertas mayor y menor, recuento de ofertas y
-- de ofertas de pymes. El procedimiento y el tipo de contrato describen cómo
-- contrató el COMPRADOR: los publica el anuncio una vez, son los mismos para
-- todo licitador y se conocen antes de la primera oferta. La decisión 17 ya
-- nombra el procedimiento como la señal de competencia que le queda al BOE.
-- Los dos conjuntos cerrados de la decisión 16 (`Contrato._fields` y las
-- columnas de `contrato`) crecen en exactamente estos cuatro nombres, con
-- nota fechada en `specs/storage/00-decisions.md`.
--
-- ## (c) `NULL` o no vacío, y ninguna CHECK sobre el código
--
-- Cada columna lleva la regla I1 de `0007` en la forma de `0013`: `NULL`
-- quiere decir "la fuente no lo publicó" y es legítimo; `''` no quiere decir
-- nada. El parser convierte `codigo=""` en `NULL`. **No hay CHECK sobre qué
-- códigos existen**: con 18 anuncios de un día a la vista, cerrar el
-- conjunto en un fichero que se congela al aplicarse sería la apuesta que
-- `0013` (c) ya rechazó. Se guardan el código y el texto tal cual, sin
-- mapear (decisión 4 del dueño).
--
-- ## (d) El grano: el procedimiento es del anuncio, la fila es del lote
--
-- `contrato` lleva una fila por lote y adjudicatario, y el procedimiento se
-- repite en cada lote de un mismo anuncio. Quien lo agregue cuenta `lotes` y
-- `anuncios` (`count(DISTINCT documento_id)`), nunca "contratos".
--
-- ## (e) Lo que cuesta
--
-- `PARSER_VERSION` pasa a `anuncios_l1/4` y `fila_hash` cubre las cuatro
-- columnas, así que la próxima proyección vuelve a versionar cada contrato
-- vigente (7 en 5433 hoy). `proyeccion_boe` los cuenta como `reparseados`,
-- no como corregidos: los bytes de L0 no han cambiado. Aplicar este fichero
-- en 5433 es decisión del dueño.

ALTER TABLE contrato
  ADD COLUMN procedimiento_codigo text,   -- `<analisis>/<procedimiento codigo>`
  ADD COLUMN procedimiento_raw    text,   -- su texto, tal cual se publicó
  ADD COLUMN tipo_contrato_codigo text,   -- `<analisis>/<tipo codigo>`
  ADD COLUMN tipo_contrato_raw    text;   -- su texto, tal cual se publicó

ALTER TABLE contrato
  ADD CONSTRAINT contrato_procedimiento_codigo_no_vacio
    CHECK (procedimiento_codigo IS NULL OR procedimiento_codigo <> ''),
  ADD CONSTRAINT contrato_procedimiento_raw_no_vacio
    CHECK (procedimiento_raw IS NULL OR procedimiento_raw <> ''),
  ADD CONSTRAINT contrato_tipo_contrato_codigo_no_vacio
    CHECK (tipo_contrato_codigo IS NULL OR tipo_contrato_codigo <> ''),
  ADD CONSTRAINT contrato_tipo_contrato_raw_no_vacio
    CHECK (tipo_contrato_raw IS NULL OR tipo_contrato_raw <> '');
```

The 5433 figures in (a) were measured read-only by the controller for the design (§1); do not re-measure them.

- [ ] **Step 8: Teach the store the four columns** (`src/boe_agent/db/contratos.py`)

(a) In `_CHECKS_DE_LA_FUENTE`, after `"contrato_departamento_raw_no_vacio",`, add:

```python
    # Las cuatro de `0026` (S6b): el procedimiento y el tipo de contrato
    # salen del `<analisis>` del anuncio, así que uno vacío es una anomalía
    # del BOE y no un fallo nuestro. `NULL` es legítimo -- la fuente escribe
    # `codigo=""` cuando no da procedimiento, y el parser lo vuelve `None`.
    "contrato_procedimiento_codigo_no_vacio",
    "contrato_procedimiento_raw_no_vacio",
    "contrato_tipo_contrato_codigo_no_vacio",
    "contrato_tipo_contrato_raw_no_vacio",
```

(b) Replace the `cur.execute(f"INSERT INTO {TABLA} …")` call in `guardar_contrato` with:

```python
            cur.execute(
                f"INSERT INTO {TABLA} (documento_id, lote, adjudicatario_raw,"
                " nif_adjudicatario, importe_adjudicacion,"
                " nif_organo, organo_raw, nuts_organo,"
                " departamento_codigo, departamento_raw,"
                " procedimiento_codigo, procedimiento_raw,"
                " tipo_contrato_codigo, tipo_contrato_raw,"
                " fila_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s)",
                (
                    contrato.documento_id, contrato.lote,
                    contrato.adjudicatario_raw, contrato.nif_adjudicatario,
                    contrato.importe_adjudicacion,
                    contrato.nif_organo, contrato.organo_raw,
                    contrato.nuts_organo, contrato.departamento_codigo,
                    contrato.departamento_raw,
                    contrato.procedimiento_codigo, contrato.procedimiento_raw,
                    contrato.tipo_contrato_codigo, contrato.tipo_contrato_raw,
                    contrato.fila_hash, source_url, _parser_version(),
                ),
            )
```

- [ ] **Step 9: Run the task's tests**

Run: `uv run pytest -q -rs tests/parseo/test_anuncios.py tests/db/test_contratos_esquema.py tests/db/test_contratos.py tests/db/test_adjudicatarios.py tests/bdd/test_bdd_unidad_8.py tests/comandos/test_proyeccion_boe.py`
Expected: all PASS, no `db` skips.

- [ ] **Step 10: Mutation checks**

Run each with the recipe and restore after each.

| # | file | old → new | test that must fail |
|---|---|---|---|
| 1a | `src/boe_agent/parseo/anuncios.py` | `ELEMENTO_PROCEDIMIENTO = "analisis/procedimiento"` → `ELEMENTO_PROCEDIMIENTO = ".//procedimiento"` | `test_se_lee_del_bloque_analisis_y_de_ningun_otro_sitio` |
| 1b | same | `codigo = (elemento.get("codigo") or "").strip() or None` → `codigo = elemento.get("codigo")` | `test_un_codigo_vacio_es_none_y_nunca_la_cadena_vacia` |
| 1c | same | `campos = (documento_id, lote, nombre, nif, importe, *comprador, *analisis)` → `campos = (documento_id, lote, nombre, nif, importe, *comprador)`, **and** `contratos.append(Contrato(*campos, _fila_hash(campos)))` → `contratos.append(Contrato(*campos, *analisis, _fila_hash(campos)))` (two replacements, one copy) | both tests of `TestElProcedimientoEntraEnFilaHash` |
| 1d | `src/boe_agent/db/contratos.py` | `contrato.procedimiento_codigo, contrato.procedimiento_raw,` → `None, contrato.procedimiento_raw,` | `test_las_cuatro_columnas_guardan_lo_que_el_parser_saco` |
| 1e | `migraciones/0026_procedimiento.sql` | `CHECK (procedimiento_raw IS NULL OR procedimiento_raw <> '')` → `CHECK (procedimiento_raw IS NULL OR procedimiento_raw <> 'x')` | `test_la_columna_vacia_se_rechaza_por_nombre[procedimiento_raw]` |
| 1f | same | `CHECK (procedimiento_codigo IS NULL OR procedimiento_codigo <> '')` → `CHECK (procedimiento_codigo IS NULL OR procedimiento_codigo IN ('1', '2', '3'))` | `test_un_codigo_que_nadie_ha_visto_entra` |
| 1g | `src/boe_agent/db/contratos.py` | `    "contrato_tipo_contrato_raw_no_vacio",\n` → `` (delete the line) | `TestLasRestriccionesEstanClasificadas::test_ninguna_queda_sin_clasificar` |

Mutation 1g deletes a whole line, so pass the old text with its trailing `\n` to the Python heredoc, e.g. `$'    "contrato_tipo_contrato_raw_no_vacio",\n'`. Mutation 1c runs the recipe's Python twice, one replacement each, then pytest once, then one restore. Record each red test's name and failure line for the task report.

- [ ] **Step 11: Decision 16's dated note** (`docs/superpowers/specs/storage/00-decisions.md`)

(a) In the table, at the end of row 16's text (after `See below.`), append:
` *2026-09-25 (unit S6b): the two closed sets widened by exactly four names — the award procedure and the contract type, which describe the buyer, not the bids; see below.*`

(b) After the section `## Decision 16, reaffirmed 2026-09-17 — and the column it removed after the fact` (before `## 17 - BOE stays…`), insert:

```markdown
## Decision 16, widened 2026-09-25 (unit S6b) — the procedure and the contract type are not bid data

The two closed sets that enforce this decision each gained **exactly four names**:
`procedimiento_codigo`, `procedimiento_raw`, `tipo_contrato_codigo` and `tipo_contrato_raw`.
They are `Contrato._fields` in `tests/parseo/test_anuncios.py::TestL1NoLlevaNadaDeLaPuja`
and `contrato`'s columns in `tests/db/test_contratos_esquema.py::TestLaTablaNoTieneColumnaParaLaPuja`,
the latter added by `migraciones/0026_procedimiento.sql`. Any other new name still turns
both red.

**Why these four are not bid data.** Decision 16 drops what describes the **bidders**: the
highest and lowest offers, the offer count and the SME offer count. The award procedure and
the contract type describe how the **buyer** contracted. The announcement's `<analisis>`
block publishes them once; they are the same for every bidder and are fixed before the
first offer. Decision 17 already names `procedimiento` as the competition signal BOE keeps.

Both are stored raw — code and label as published, with no mapping and no CHECK on the
code — because one BOE day showed three procedure codes (the owner's decision 4, S6b
§6). Design: [`../2026-09-25-unidad-s6b-procedimiento-propuesta.md`](../2026-09-25-unidad-s6b-procedimiento-propuesta.md).
```

- [ ] **Step 12: Commit**

```bash
git add src/boe_agent/parseo/anuncios.py migraciones/0026_procedimiento.sql src/boe_agent/db/contratos.py tests/parseo/test_anuncios.py tests/db/test_contratos_esquema.py tests/db/test_contratos.py docs/superpowers/specs/storage/00-decisions.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 1: el procedimiento de adjudicación y el tipo de contrato, código y texto tal cual, del bloque <analisis> a cuatro columnas de contrato (0026, NULL o no vacías, sin CHECK sobre el código); entran en fila_hash y el parser pasa a anuncios_l1/4; los dos conjuntos cerrados de la decisión 16 crecen en exactamente esos cuatro nombres, con nota fechada

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: The `reparseado` outcome

A parser bump re-versions every current contract. Without this task, the history would record each re-versioning as `modificado`, which reads as a source correction. `contrato` has no `content_hash` (`0010`), so "the bytes did not change" is decided from L0 instead:
- `proyeccion_boe` always projects the **latest** observation of each announcement (`documentos_integros.anuncios_de`);
- L0 appends an observation **only when the bytes change** (`guardar_documento`);
- so if today's observation was already stored when the current version was written (`fetched_at <= valid_from`, both from the database clock), the current version came from these same bytes.

**Files:**
- Modify: `src/boe_agent/db/contratos.py` (outcome constants, `_vigente`, `guardar_contrato`)
- Modify: `src/boe_agent/comandos/proyeccion_boe.py` (`Resultado`, `proyectar_ventana`, `_RESUMEN_CERO`, `proyectar`, `_informar`, `_main_una_ventana`)
- Modify: `tests/db/test_contratos.py`
- Modify: `tests/db/test_adjudicatarios.py` (one call site)
- Modify: `tests/comandos/test_proyeccion_boe.py`

**Interfaces:**
- Consumes: Task 1's `Contrato` and `anuncios._fila_hash`.
- Produces:
  - `db.contratos.CONTRATO_NUEVO = "nuevo"`, `CONTRATO_SIN_CAMBIOS = "sin_cambios"`, `CONTRATO_MODIFICADO = "modificado"`, `CONTRATO_REPARSEADO = "reparseado"`, and `DESENLACES_DE_CONTRATO`, the four in that order.
  - `guardar_contrato(conn, contrato: Contrato, *, source_url: str, fetched_at: datetime) -> str`. `fetched_at` is **required**.
  - `proyeccion_boe.Resultado.reparseados: int = 0` as the **last** field, and a `"reparseados"` key in the range summary.

- [ ] **Step 1: Write the failing store tests** (`tests/db/test_contratos.py`)

Replace `_guardar` with:

```python
def _ahora(conn):
    """El reloj de la base, que es el que pone `l0_documentos.fetched_at` y
    `contrato.valid_from`. El de Python no vale: el contenedor puede ir
    desfasado del anfitrión."""
    return conn.execute("SELECT clock_timestamp()").fetchone()[0]


def _guardar(conn, *, fetched_at=None, **cambios) -> str:
    """`fetched_at` por defecto es "ahora": unos bytes observados después de
    toda versión ya escrita, que es lo que un contrato cambiado significa en
    las pruebas que no hablan de reparseo."""
    return contratos.guardar_contrato(
        conn, _contrato(**cambios), source_url="https://www.boe.es/x",
        fetched_at=_ahora(conn) if fetched_at is None else fetched_at,
    )
```

In `TestLaFixturaEnteraEntra`, change the call to

```python
                assert contratos.guardar_contrato(
                    conn, contrato, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                ) == "nuevo"
```

After `class TestReejecutar`, add:

```python
#: Unos bytes observados mucho antes de cualquier `valid_from` de estas pruebas.
OBSERVADO_ANTES = datetime(2025, 1, 15, tzinfo=timezone.utc)

#: Lo que el parser `/3` producía: sin los cuatro campos de `<analisis>`.
SIN_ANALISIS = dict(
    procedimiento_codigo=None, procedimiento_raw=None,
    tipo_contrato_codigo=None, tipo_contrato_raw=None,
)


class TestUnCambioDelParserNoEsUnaCorreccion:
    """S6b, §7 del diseño. `concesiones_versionadas` distingue `corregida` de
    `reparseada`; `contrato` no lo hacía, y un cambio de `PARSER_VERSION`
    re-escribía cada contrato vigente como `modificado`, que en la historia
    se lee "el BOE corrigió esto". `contrato` no tiene `content_hash`: los
    bytes se juzgan por la observación de L0 que se está proyectando."""

    def test_los_mismos_bytes_con_otro_parser_son_reparseado(self, conn, monkeypatch):
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        assert _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS) == "nuevo"
        monkeypatch.undo()

        desenlace = _guardar(conn, fetched_at=OBSERVADO_ANTES, fila_hash="d" * 64)

        assert desenlace == contratos.CONTRATO_REPARSEADO
        # Append-only igual que `modificado`: la vieja se cierra y se conserva.
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, valid_to IS NULL FROM contrato"
                " ORDER BY version_id"
            )
            assert cur.fetchall() == [
                ("anuncios_l1/3", False), (anuncios.PARSER_VERSION, True),
            ]

    def test_bytes_observados_despues_son_modificado_aunque_cambie_el_parser(
        self, conn, monkeypatch
    ):
        # Cuando se mueven las dos cosas manda la corrección, la afirmación
        # más fuerte: la misma regla que `concesiones_versionadas`.
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS)
        monkeypatch.undo()

        assert _guardar(conn, fila_hash="d" * 64) == contratos.CONTRATO_MODIFICADO

    def test_bytes_observados_en_el_instante_de_la_vigente_son_los_mismos(
        self, conn, monkeypatch
    ):
        # La frontera: `fetched_at == valid_from` dice que esos bytes ya
        # estaban cuando se escribió la vigente.
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        _guardar(conn, fetched_at=OBSERVADO_ANTES, **SIN_ANALISIS)
        monkeypatch.undo()
        (valid_from,) = conn.execute("SELECT valid_from FROM contrato").fetchone()

        assert _guardar(conn, fetched_at=valid_from, fila_hash="d" * 64) == (
            contratos.CONTRATO_REPARSEADO
        )

    def test_los_cuatro_desenlaces_son_cuatro_textos(self):
        assert contratos.DESENLACES_DE_CONTRATO == (
            "nuevo", "sin_cambios", "modificado", "reparseado",
        )
```

In `tests/db/test_adjudicatarios.py`, add `from datetime import datetime, timezone` to the imports and change the call at ~line 239 to

```python
                contratos.guardar_contrato(
                    conn, contrato, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                )
```

- [ ] **Step 2: Write the failing command tests** (`tests/comandos/test_proyeccion_boe.py`)

Append at the end of the file:

```python
def _parser_de_antes(monkeypatch) -> None:
    """El parser `anuncios_l1/3`: los mismos contratos sin los cuatro campos
    de `<analisis>` y con el `fila_hash` de entonces, sobre los diez primeros
    campos. Es exactamente lo que 5433 guarda hoy."""
    parsear_actual = anuncios.parsear

    def parsear_v3(texto: str, documento_id: str):
        salida = parsear_actual(texto, documento_id)
        if not isinstance(salida, list):
            return salida
        return [
            c._replace(
                procedimiento_codigo=None, procedimiento_raw=None,
                tipo_contrato_codigo=None, tipo_contrato_raw=None,
                fila_hash=anuncios._fila_hash(tuple(c)[:10]),
            )
            for c in salida
        ]

    monkeypatch.setattr(proyeccion_boe.anuncios, "parsear", parsear_v3)
    monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")


@pytest.mark.db
class TestUnCambioDelParserSaleReparseado:
    """S6b. Re-proyectar tras subir `PARSER_VERSION` re-escribe cada contrato
    vigente, y el parte lo tiene que llamar por su nombre: `reparseado`, no
    un contrato que el BOE corrigió."""

    def test_la_pasada_con_el_parser_nuevo_es_reparseado_y_la_siguiente_sin_cambios(
        self, conn, monkeypatch
    ):
        _cargar_l0(conn)
        _parser_de_antes(monkeypatch)
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()

        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        tercera = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        assert primera.contratos == segunda.contratos == 30
        assert (segunda.reparseados, segunda.sin_cambios) == (30, 0)
        assert (tercera.reparseados, tercera.sin_cambios) == (0, 30)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT parser_version, count(*) FROM contrato"
                " WHERE valid_to IS NULL GROUP BY 1"
            )
            assert cur.fetchall() == [(anuncios.PARSER_VERSION, 30)]
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NOT NULL")
            assert cur.fetchone()[0] == 30

    def test_un_anuncio_que_la_fuente_corrigio_no_se_cuenta_como_reparseado(
        self, conn, monkeypatch
    ):
        _cargar_l0(conn)
        _parser_de_antes(monkeypatch)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()
        # El BOE publica otra versión de un anuncio: nueva observación en L0.
        ruta = "tests/fixtures/boe/anuncios/BOE-B-2025-8960.xml"
        texto = open(ruta, encoding="utf-8").read()
        assert "Medios Personales" in texto
        assert docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=VENTANA, documento_id="BOE-B-2025-8960",
            contenido=texto.replace("Medios Personales", "Medios Humanos"),
            source_url="https://www.boe.es/diario_boe/xml.php?id=BOE-B-2025-8960",
        ) == "modificado"

        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)

        # 29 reparseados y uno que no es ni reparseado ni sin cambios.
        assert (segunda.contratos, segunda.reparseados, segunda.sin_cambios) == (30, 29, 0)


class TestLosReparseadosSeInforman:
    """Sin base: las dos líneas del parte y el resumen del rango."""

    def _resultado(self) -> proyeccion_boe.Resultado:
        return proyeccion_boe.Resultado(
            VENTANA, 46, 29, 17, 30, 0, 0, reparseados=30,
        )

    def test_la_linea_del_dia_los_nombra_dentro_del_parentesis(self, capsys):
        # Son un subconjunto de `contratos`, como `sin cambios`: van dentro
        # del mismo paréntesis y no como un número suelto.
        proyeccion_boe._informar(self._resultado())
        assert "30 contratos (0 sin cambios, 30 reparseados)" in capsys.readouterr().out

    def test_la_linea_de_una_ventana_suelta_los_nombra(self, monkeypatch, capsys):
        monkeypatch.setattr(
            proyeccion_boe, "proyectar_ventana", lambda conn, ventana: self._resultado()
        )
        proyeccion_boe._main_una_ventana(None, VENTANA)
        assert (
            f"{VENTANA}: 30 contratos proyectados (0 sin cambios, 30 reparseados)"
            in capsys.readouterr().out
        )

    def test_el_resumen_del_rango_los_suma(self, monkeypatch):
        _plan_de_ventanas(
            monkeypatch,
            {
                "2025-01-01": proyeccion_boe.Resultado(
                    "2025-01-01", 5, 5, 0, 5, 0, 0, reparseados=5),
                "2025-01-02": proyeccion_boe.Resultado(
                    "2025-01-02", 3, 3, 0, 3, 0, 0, reparseados=3),
            },
        )
        resumen = proyeccion_boe.proyectar(
            _ConexionDePapel(), date(2025, 1, 1), date(2025, 1, 2)
        )
        assert resumen["reparseados"] == 8
```

- [ ] **Step 3: Run them and see them fail**

Run: `uv run pytest -q -rs tests/db/test_contratos.py tests/db/test_adjudicatarios.py tests/comandos/test_proyeccion_boe.py`
Expected: FAIL. `guardar_contrato` rejects the new keyword (`TypeError: … unexpected keyword argument 'fetched_at'`), `contratos` has no `CONTRATO_REPARSEADO`, and `Resultado` has no field `reparseados`.

- [ ] **Step 4: Implement the outcome in the store** (`src/boe_agent/db/contratos.py`)

(a) Add `from datetime import datetime` to the imports.

(b) After `DESENLACES_DE_CUARENTENA`, add:

```python
#: Los cuatro desenlaces de `guardar_contrato`, en un solo sitio por el mismo
#: motivo que `DESENLACES_DE_CUARENTENA`.
#:
#: `CONTRATO_REPARSEADO` (S6b, 2026-09-25) es el hermano de
#: `concesiones_versionadas.ESTADO_REPARSEADA`: la fila cambia porque cambió
#: el parser, no porque el BOE publicara otra cosa. Sin él, subir
#: `PARSER_VERSION` escribía una versión nueva de cada contrato vigente
#: llamada `modificado`, y la historia no distinguía una corrección de la
#: fuente de un arreglo nuestro.
CONTRATO_NUEVO = "nuevo"
CONTRATO_SIN_CAMBIOS = "sin_cambios"
CONTRATO_MODIFICADO = "modificado"
CONTRATO_REPARSEADO = "reparseado"
DESENLACES_DE_CONTRATO = (
    CONTRATO_NUEVO, CONTRATO_SIN_CAMBIOS, CONTRATO_MODIFICADO, CONTRATO_REPARSEADO,
)
```

(c) Replace `_vigente` and `guardar_contrato` (everything from `def _vigente` to the end of `guardar_contrato`, just before `def _parser_version`) with:

```python
def _vigente(cur, documento_id: str, lote: str | None) -> tuple[str, datetime] | None:
    """`(fila_hash, valid_from)` de la versión viva de `(documento_id, lote)`,
    o `None` si no hay."""
    cur.execute(
        f"SELECT fila_hash, valid_from FROM {TABLA}"
        " WHERE documento_id = %s AND coalesce(lote, '-') = coalesce(%s, '-')"
        "   AND valid_to IS NULL",
        (documento_id, lote),
    )
    return cur.fetchone()


def guardar_contrato(
    conn, contrato: Contrato, *, source_url: str, fetched_at: datetime
) -> str:
    """Guarda un contrato y confirma. Devuelve uno de `DESENLACES_DE_CONTRATO`.

    `fetched_at` es el de la observación de `l0_documentos` cuyos bytes
    produjeron `contrato`. Frente a la versión viva de `(documento_id, lote)`:

    - no hay versión viva -> `nuevo`;
    - mismo `fila_hash` -> `sin_cambios`, y cero escrituras;
    - otro `fila_hash`, y esos bytes ya estaban en L0 cuando se escribió la
      viva (`fetched_at <= valid_from`) -> `reparseado`: la fuente no cambió,
      cambió el parser. Normalmente con otro `PARSER_VERSION`; si la versión
      es la misma, el parser cambió sin subirla -- un defecto nuestro, que
      sigue sin ser una corrección del BOE;
    - otro `fila_hash` y bytes observados después -> `modificado`: el BOE
      publicó otra cosa. Si además cambió el parser, manda la corrección, la
      afirmación más fuerte, igual que en `concesiones_versionadas`.

    `reparseado` y `modificado` escriben lo mismo: cierran la viva y añaden
    la nueva. Sólo cambia cómo se cuentan.

    Por qué la fecha y no un hash de los bytes: `contrato` no tiene
    `content_hash` (`0010`), y añadirlo sería una columna fuera del conjunto
    cerrado que la decisión 16 vigila y que S6b amplió en cuatro nombres, no
    cinco. La fecha basta porque `proyeccion_boe` proyecta siempre la ÚLTIMA
    observación de cada anuncio (`documentos_integros.anuncios_de`) y L0 sólo
    añade una observación cuando los bytes cambian
    (`documentos_integros.guardar_documento`): si la de hoy ya existía al
    escribirse la viva, la viva salió de estos mismos bytes. Las dos marcas
    las pone el reloj de la base (`now()`). Supone que no se recoge y se
    proyecta el mismo día a la vez."""
    with conn.cursor() as cur:
        anterior = _vigente(cur, contrato.documento_id, contrato.lote)

    if anterior is not None and anterior[0] == contrato.fila_hash:
        # Cero escrituras. El rollback cierra la transacción de sólo lectura:
        # sin él, un llamante que no cierre la conexión la deja
        # idle-in-transaction durante todo un día de cuarenta y seis anuncios.
        conn.rollback()
        return CONTRATO_SIN_CAMBIOS

    try:
        with conn.cursor() as cur:
            if anterior is not None:
                cur.execute(
                    f"UPDATE {TABLA} SET valid_to = now()"
                    " WHERE documento_id = %s"
                    "   AND coalesce(lote, '-') = coalesce(%s, '-')"
                    "   AND valid_to IS NULL",
                    (contrato.documento_id, contrato.lote),
                )
            cur.execute(
                f"INSERT INTO {TABLA} (documento_id, lote, adjudicatario_raw,"
                " nif_adjudicatario, importe_adjudicacion,"
                " nif_organo, organo_raw, nuts_organo,"
                " departamento_codigo, departamento_raw,"
                " procedimiento_codigo, procedimiento_raw,"
                " tipo_contrato_codigo, tipo_contrato_raw,"
                " fila_hash, source_url, parser_version)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
                " %s, %s, %s, %s, %s, %s, %s)",
                (
                    contrato.documento_id, contrato.lote,
                    contrato.adjudicatario_raw, contrato.nif_adjudicatario,
                    contrato.importe_adjudicacion,
                    contrato.nif_organo, contrato.organo_raw,
                    contrato.nuts_organo, contrato.departamento_codigo,
                    contrato.departamento_raw,
                    contrato.procedimiento_codigo, contrato.procedimiento_raw,
                    contrato.tipo_contrato_codigo, contrato.tipo_contrato_raw,
                    contrato.fila_hash, source_url, _parser_version(),
                ),
            )
        conn.commit()
    except psycopg.errors.CheckViolation as exc:
        conn.rollback()
        if exc.diag.constraint_name in _CHECKS_DE_LA_FUENTE:
            raise ContratoIncoherente(
                f"{contrato.documento_id} lote {contrato.lote}: "
                f"{exc.diag.constraint_name}"
            ) from exc
        raise
    except Exception:
        # Sin esto, una `UniqueViolation` deja la transacción abortada y toda
        # sentencia posterior falla con `InFailedSqlTransaction`: el conductor
        # emitiría cuarenta y cinco errores en cascada por un solo fallo.
        conn.rollback()
        raise

    if anterior is None:
        return CONTRATO_NUEVO
    return CONTRATO_REPARSEADO if fetched_at <= anterior[1] else CONTRATO_MODIFICADO
```

- [ ] **Step 5: Implement the outcome in the driver** (`src/boe_agent/comandos/proyeccion_boe.py`)

(a) `Resultado`: add a field after `reabiertas: int = 0`:

```python
    reparseados: int = 0
```

and append a paragraph to its docstring:

```
    `reparseados` es, como `sin_cambios`, un subconjunto de `contratos`: los
    que se re-escribieron porque cambió el parser y no la fuente -- los bytes
    de L0 que los produjeron ya estaban cuando se escribió su versión viva
    (`db/contratos.py::guardar_contrato`). Sin él, subir `PARSER_VERSION` se
    leería en el parte como treinta correcciones del BOE (S6b).
```

(b) In `proyectar_ventana`, change the counters line to

```python
    formalizaciones = sin_adjudicacion = escritos = sin_cambios = cuarentenados = 0
    resueltas = reabiertas = reparseados = 0
```

and replace the contract loop with

```python
        for contrato in salida:
            estado = db_contratos.guardar_contrato(
                conn, contrato, source_url=source_url, fetched_at=fetched_at
            )
            escritos += 1
            if estado == db_contratos.CONTRATO_SIN_CAMBIOS:
                sin_cambios += 1
            elif estado == db_contratos.CONTRATO_REPARSEADO:
                reparseados += 1
```

and the `return` with

```python
    return Resultado(
        ventana, len(filas), formalizaciones, sin_adjudicacion,
        escritos, sin_cambios, cuarentenados, resueltas, reabiertas, reparseados,
    )
```

(c) In `_RESUMEN_CERO`, add `"reparseados": 0,` after `"reabiertas": 0,`. In `proyectar`, after `resumen["reabiertas"] += resultado.reabiertas`, add `resumen["reparseados"] += resultado.reparseados`.

(d) In `_informar`, change the contracts fragment to

```python
        f"{resultado.contratos} contratos ({resultado.sin_cambios} sin cambios, "
        f"{resultado.reparseados} reparseados), "
```

Add a sentence to its docstring: `` `reparseados` va dentro del paréntesis de `contratos` por la misma razón: es un subconjunto suyo. ``

(e) In `_main_una_ventana`, change the second `print` to

```python
    print(
        f"{r.ventana}: {r.contratos} contratos proyectados "
        f"({r.sin_cambios} sin cambios, {r.reparseados} reparseados)"
    )
```

- [ ] **Step 6: Run the task's tests**

Run: `uv run pytest -q -rs tests/db/test_contratos.py tests/db/test_adjudicatarios.py tests/comandos/test_proyeccion_boe.py tests/bdd/test_bdd_unidad_8.py`
Expected: all PASS, including the pre-existing `modificado` tests (`test_un_contrato_cambiado_cierra_el_viejo_y_lo_conserva`, `test_un_comprador_distinto_sobre_el_mismo_grano_abre_version_nueva`). `tests/bdd/test_bdd_unidad_8.py` is the only BDD file that imports `proyeccion_boe` or `guardar_contrato` (checked with `grep -ln`).

- [ ] **Step 7: Mutation checks**

| # | file | old → new | test that must fail |
|---|---|---|---|
| 2a | `src/boe_agent/db/contratos.py` | `return CONTRATO_REPARSEADO if fetched_at <= anterior[1] else CONTRATO_MODIFICADO` → `return CONTRATO_MODIFICADO` | `test_los_mismos_bytes_con_otro_parser_son_reparseado`, `test_la_pasada_con_el_parser_nuevo_es_reparseado_y_la_siguiente_sin_cambios` |
| 2b | same | same line → `return CONTRATO_REPARSEADO` | `test_bytes_observados_despues_son_modificado_aunque_cambie_el_parser`, `test_un_anuncio_que_la_fuente_corrigio_no_se_cuenta_como_reparseado` |
| 2c | same | `fetched_at <= anterior[1]` → `fetched_at < anterior[1]` | `test_bytes_observados_en_el_instante_de_la_vigente_son_los_mismos` |
| 2d | `src/boe_agent/comandos/proyeccion_boe.py` | `source_url=source_url, fetched_at=fetched_at` → `source_url=source_url, fetched_at=fetched_at.replace(year=2999)` | `test_la_pasada_con_el_parser_nuevo_es_reparseado_y_la_siguiente_sin_cambios` |
| 2e | same | `                reparseados += 1` → `                pass` | same test |
| 2f | same | `{resultado.reparseados} reparseados), ` → `), ` | `test_la_linea_del_dia_los_nombra_dentro_del_parentesis` |
| 2g | same | `        resumen["reparseados"] += resultado.reparseados` → `        pass` | `test_el_resumen_del_rango_los_suma` |

- [ ] **Step 8: Commit**

```bash
git add src/boe_agent/db/contratos.py src/boe_agent/comandos/proyeccion_boe.py tests/db/test_contratos.py tests/db/test_adjudicatarios.py tests/comandos/test_proyeccion_boe.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 2: el desenlace reparseado. guardar_contrato recibe el fetched_at de la observación de L0 y, si esos bytes ya estaban cuando se escribió la versión viva, cuenta el cambio de fila_hash como reparseado y no como modificado (contrato no tiene content_hash; si cambian las dos cosas manda la corrección, como en concesiones); proyeccion_boe lo cuenta en Resultado, en el resumen del rango y en las dos líneas del parte

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `v_adjudicacion`, the `v_cobertura` row and `v_metrica_procedimiento` in `0026`

The metric reads `v_adjudicacion`, as P7's contract views do: that view is BOE's serving surface and the only definition of the mask predicate (`adjudicatario_sin_clave`, which `tests/dominio/test_mascara.py` guards). Reading `contrato` directly would need a second copy of the `LIKE '%*%'`. So `v_adjudicacion` is re-created in `0026` with `0014`'s body plus the four columns at the end. `CREATE OR REPLACE VIEW` can only add columns there, and `v_cobertura` and the metric views depend on it. Both re-created bodies are **generated** from their frozen files by a script, never retyped.

**Files:**
- Modify: `migraciones/0026_procedimiento.sql` (append the second half with the script below)
- Create: `tests/db/test_procedimiento_texto.py`
- Modify: `tests/db/test_metricas.py` (a new class)
- Modify: `tests/db/test_vistas.py` (the C13 set; a companion test)
- Modify: `tests/db/test_vistas_esquema.py` (`COLUMNAS_ADJUDICACION`)
- Modify: `tests/db/test_metricas_esquema.py` (`COLUMNAS`, two test names)
- Modify: `tests/db/test_descartes_vigentes_texto.py` (the "last to define" test, reworded as `0022`'s was)
- Modify: `tests/bdd/features/unidades/unidad-p7-ninguna-metrica-sin-sus-companeras.feature` and `tests/bdd/test_metricas.py` (seven → eight views)

**Interfaces:**
- Consumes: Task 1's columns; Task 2's `guardar_contrato(..., fetched_at=...)`.
- Produces:
  - `v_adjudicacion` gains `procedimiento_codigo, procedimiento_raw, tipo_contrato_codigo, tipo_contrato_raw` at the end.
  - `v_metrica_procedimiento(libro text, procedimiento_codigo text, procedimientos_raw text, anuncios bigint, lotes bigint, euros numeric, euros_sin_clave numeric)`.
  - `v_cobertura` row `('contratos', 'lote sin procedimiento', NULL, n, d, 'lotes vigentes (filas vigentes de contrato)')`.

- [ ] **Step 1: Write the text bindings** (create `tests/db/test_procedimiento_texto.py`)

```python
"""Ataduras de texto de `migraciones/0026_procedimiento.sql` (unidad S6b).

`0026` hace cinco cosas y ninguna más, y cada una se ata aquí:

- dos `ALTER TABLE contrato` (las cuatro columnas y sus cuatro CHECK);
- **`v_adjudicacion` re-creada**: su cuerpo de `0014` con las cuatro columnas
  al final y nada más movido -- es la definición única del predicado de la
  máscara;
- **`v_cobertura` re-creada**: el cuerpo de `0023` carácter por carácter
  (sin comentarios) y UNA fila detrás, como `0021` y `0022`;
- **`v_metrica_procedimiento`**, con las guardas de P7: `libro` primero y
  ningún predicado de cobertura (`tests/db/test_metricas_texto.py`), y los
  nombres del §7 del diseño: agrupa por el código, nunca cuenta "contratos".

Las guardas de P7 se aplican al CUERPO de la vista y no al fichero: el
fichero re-crea `v_cobertura`, cuyo nombre está en `PROHIBIDOS` y cuyo cuerpo
lleva un `FILTER (WHERE … IS NULL)` que es justo una cifra de cobertura.

Sin base de datos: no lleva `db`.
"""

from __future__ import annotations

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0026_procedimiento.sql"
ADJUDICACION_ANTERIOR = RAIZ / "migraciones" / "0014_vistas.sql"
COBERTURA_ANTERIOR = RAIZ / "migraciones" / "0023_descartes_vigentes.sql"
COLUMNAS_NUEVAS = (
    "procedimiento_codigo",
    "procedimiento_raw",
    "tipo_contrato_codigo",
    "tipo_contrato_raw",
)

#: El principio de cada sentencia de `0026`, en orden, con los blancos
#: normalizados.
SENTENCIAS = (
    "ALTER TABLE contrato ADD COLUMN procedimiento_codigo text,",
    "ALTER TABLE contrato ADD CONSTRAINT contrato_procedimiento_codigo_no_vacio",
    "CREATE OR REPLACE VIEW v_adjudicacion AS",
    "CREATE OR REPLACE VIEW v_cobertura (",
    "CREATE VIEW v_metrica_procedimiento AS",
)


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


def _normalizado(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _sentencias() -> list[str]:
    # Ningún `;` vive dentro de una cadena en `0026` (comprobado): partir por
    # `;` el SQL sin comentarios da las sentencias.
    return [
        _normalizado(s) for s in sin_comentarios(_crudo(MIGRACION)).split(";") if s.strip()
    ]


class TestLasCincoSentencias:
    def test_son_exactamente_estas_cinco_y_en_este_orden(self):
        sentencias = _sentencias()
        assert len(sentencias) == len(SENTENCIAS), [s[:70] for s in sentencias]
        for sentencia, inicio in zip(sentencias, SENTENCIAS):
            assert sentencia.startswith(inicio), (sentencia[:90], inicio)

    def test_ninguna_escribe_ni_borra(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), palabra


class TestVAdjudicacionSoloGanaLasCuatroColumnas:
    def test_0026_es_la_ultima_que_la_define(self):
        assert ultima_que_define_vista("v_adjudicacion") == MIGRACION

    def test_es_el_cuerpo_de_0014_con_las_cuatro_al_final(self):
        nuevo = _normalizado(cuerpo_de_vista(_crudo(MIGRACION), "v_adjudicacion"))
        viejo = _normalizado(cuerpo_de_vista(_crudo(ADJUDICACION_ANTERIOR), "v_adjudicacion"))
        cola = ", ".join(f"k.{c}" for c in COLUMNAS_NUEVAS)
        assert "o.dominio_politica FROM" in viejo
        assert nuevo == viejo.replace(
            "o.dominio_politica FROM", f"o.dominio_politica, {cola} FROM"
        ), "v_adjudicacion en 0026 no es la de 0014 más las cuatro columnas al final"


class TestVCoberturaSoloAnadeUnaFila:
    def _anterior(self) -> str:
        return cuerpo_de_vista(_crudo(COBERTURA_ANTERIOR), "v_cobertura").rstrip()

    def _nueva(self) -> str:
        return cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")

    def test_0026_es_la_ultima_que_la_define(self):
        assert ultima_que_define_vista("v_cobertura") == MIGRACION

    def test_el_cuerpo_de_0023_es_el_principio_del_de_0026(self):
        assert self._nueva().startswith(self._anterior()), (
            "el cuerpo de `v_cobertura` en `0026` no empieza por el de `0023`: "
            "una fila anterior cambió, y las cifras de cobertura tienen UNA definición"
        )

    def test_lo_anadido_es_la_fila_lote_sin_procedimiento_y_nada_mas(self):
        resto = self._nueva()[len(self._anterior()):]
        assert resto.count("UNION ALL") == 1, resto
        assert "SELECT 'contratos', 'lote sin procedimiento', NULL," in resto
        assert "FILTER (WHERE procedimiento_codigo IS NULL)" in resto
        assert "'lotes vigentes (filas vigentes de contrato)'" in resto
        assert re.search(r"FROM v_adjudicacion\s*$", resto), resto


class TestLaMetricaEnLaDisciplinaDeP7:
    def _cuerpo(self) -> str:
        return cuerpo_de_vista(_crudo(MIGRACION), "v_metrica_procedimiento")

    def test_libro_primero(self):
        assert re.match(
            r"\s*AS\s+SELECT\s+'contratos'::text\s+AS\s+libro\s*,",
            self._cuerpo(), flags=re.IGNORECASE,
        ), self._cuerpo()[:80]

    def test_ningun_predicado_de_cobertura(self):
        for nombre, patron in PROHIBIDOS.items():
            encontrado = re.search(patron, self._cuerpo(), flags=re.IGNORECASE)
            assert encontrado is None, (nombre, encontrado and encontrado.group(0))

    def test_ningun_filter_sobre_un_nulo(self):
        assert not re.search(
            r"FILTER\s*\(\s*WHERE[^)]*\bIS\s+NULL\b", self._cuerpo(), flags=re.IGNORECASE
        )

    def test_agrupa_por_el_codigo_y_no_por_el_texto(self):
        # §7: el texto es verbatim y puede variar para un mismo código.
        assert re.search(r"GROUP BY procedimiento_codigo\s*$", self._cuerpo()), (
            self._cuerpo()[-80:]
        )

    def test_ninguna_columna_se_llama_contratos(self):
        # §7: el grano es el lote; los denominadores se llaman `lotes` y
        # `anuncios`.
        assert not re.search(r"\bAS\s+contratos\b", self._cuerpo(), flags=re.IGNORECASE)
```

- [ ] **Step 2: Write the behaviour tests**

(a) In `tests/db/test_metricas.py`, add to the imports

```python
import glob
from datetime import datetime, timezone

from boe_agent.db import contratos
from boe_agent.parseo import anuncios
from boe_agent.parseo.anuncios import ContratoEnCuarentena
```

and append:

```python
def _p(documento_id: str, lote, importe: str, codigo, texto, nif="A08435356") -> dict:
    """Una fila de `contrato` con su procedimiento. Las cuatro claves van en
    todas: `_sembrar_contratos` toma las columnas de la primera fila."""
    return {
        "documento_id": documento_id, "lote": lote,
        "importe_adjudicacion": Decimal(importe), "nif_adjudicatario": nif,
        "procedimiento_codigo": codigo, "procedimiento_raw": texto,
        "tipo_contrato_codigo": None, "tipo_contrato_raw": None,
    }


class TestMezclaDeProcedimientos:
    """S6b. Una fila por `procedimiento_codigo` y la NULA también; `anuncios`
    y `lotes`, nunca "contratos"; los textos publicados bajo un código, todos."""

    def test_cada_codigo_una_fila_y_la_nula_tambien(self, conn):
        _sembrar_contratos(
            conn,
            [
                _p("BOE-B-2025-9100", None, "1000.00", "1", "Abierto"),
                # Un anuncio con dos lotes: un anuncio, dos lotes.
                _p("BOE-B-2025-9101", "1", "700.00", "3", "Negociado sin publicidad"),
                _p("BOE-B-2025-9101", "2", "300.00", "3", "Negociado sin publicidad",
                   nif="****6603*"),
                _p("BOE-B-2025-9102", None, "50.00", None, None),
                # El mismo código con otra grafía, y un NIF que no llegó.
                _p("BOE-B-2025-9103", None, "20.00", "1", "ABIERTO", nif=None),
                # La lápida: no cuenta en nada.
                _p("BOE-B-2025-9104", None, "9000.00", "3", "Negociado sin publicidad"),
            ],
        )
        _lapida(conn, "contrato", "documento_id = 'BOE-B-2025-9104'")
        filas = _todo(
            conn, "SELECT * FROM v_metrica_procedimiento ORDER BY procedimiento_codigo"
        )
        assert [f[:2] + f[3:] for f in filas] == [
            ("contratos", "1", 2, 2, Decimal("1020.00"), Decimal("20.00")),
            ("contratos", "3", 1, 2, Decimal("1000.00"), Decimal("300.00")),
            ("contratos", None, 1, 1, Decimal("50.00"), Decimal("0")),
        ]
        # Los textos de un código, todos y sin elegir; el orden depende de la
        # intercalación, así que se comparan como conjunto.
        assert sorted(filas[0][2].split(" | ")) == sorted(["Abierto", "ABIERTO"])
        assert filas[1][2] == "Negociado sin publicidad"
        assert filas[2][2] is None

    def test_la_fixtura_entera_desde_el_parser(self, conn):
        # Del XML a la vista: las 30 filas de las 29 formalizaciones. El
        # dinero sin clave es el de los cuatro NIF enmascarados, todos en
        # anuncios `Abierto`.
        for ruta in sorted(glob.glob("tests/fixtures/boe/anuncios/*.xml")):
            identificador = ruta.split("/")[-1][:-4]
            texto = open(ruta, encoding="utf-8").read()
            try:
                salida = anuncios.parsear(texto, identificador)
            except anuncios.NoEsUnaFormalizacion:
                continue
            assert not isinstance(salida, ContratoEnCuarentena), identificador
            for contrato in salida:
                contratos.guardar_contrato(
                    conn, contrato, source_url="https://www.boe.es/x",
                    fetched_at=datetime(2025, 3, 12, tzinfo=timezone.utc),
                )
        assert _todo(
            conn, "SELECT * FROM v_metrica_procedimiento ORDER BY procedimiento_codigo"
        ) == [
            ("contratos", "1", "Abierto", 23, 24, Decimal("8416946.95"), Decimal("1883397.14")),
            ("contratos", "3", "Negociado sin publicidad", 3, 3, Decimal("155048.60"), Decimal("0")),
            ("contratos", None, None, 3, 3, Decimal("219672.60"), Decimal("0")),
        ]
```

(b) In `tests/db/test_vistas.py`, in `TestCadaCifraTraeSuDenominador` after `test_un_comprador_sin_fila_en_organo_tiene_su_propia_companera`, add:

```python
    def test_un_lote_sin_procedimiento_tiene_su_propia_companera(self, conn):
        # `0026` (S6b): la compañera de la fila NULA de
        # `v_metrica_procedimiento`. Por lotes, que es el grano de la fila.
        _sembrar_contratos(
            conn,
            [
                {"documento_id": f"BOE-B-2025-{n}", "procedimiento_codigo": codigo,
                 "procedimiento_raw": texto}
                for n, codigo, texto in (
                    (7301, "1", "Abierto"), (7302, None, None),
                    (7303, None, None), (7304, None, None),
                )
            ],
        )
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE contrato SET valid_to = now()"
                " WHERE documento_id = 'BOE-B-2025-7304'"
            )
        fila = _fila(
            conn,
            "SELECT numerador, denominador, poblacion FROM v_cobertura"
            " WHERE libro = 'contratos'"
            "   AND figura = 'lote sin procedimiento'"
            "   AND ventana IS NULL",
        )
        assert fila == (
            Decimal("2"), Decimal("3"), "lotes vigentes (filas vigentes de contrato)",
        )
```

In `TestLasCompaneras.test_cada_vista_de_servicio_tiene_libro_en_cobertura`, add to the expected set, after `"v_metrica_solapamiento",`:

```python
            # `0026` (S6b): la mezcla de procedimientos. Su libro es
            # `contratos`, y su NULO tiene compañera: 'lote sin procedimiento'.
            "v_metrica_procedimiento",
```

(c) In `tests/db/test_vistas_esquema.py`, add to `COLUMNAS_ADJUDICACION`: `"procedimiento_codigo", "procedimiento_raw", "tipo_contrato_codigo", "tipo_contrato_raw",`. Change its comment to `#: Diseño §3.2, más las cuatro del procedimiento (\`0026\`, S6b).`

(d) In `tests/db/test_metricas_esquema.py`, add to `COLUMNAS`:

```python
    "v_metrica_procedimiento": [
        "libro", "procedimiento_codigo", "procedimientos_raw", "anuncios", "lotes",
        "euros", "euros_sin_clave",
    ],
```

Rename `test_son_exactamente_las_siete` to `test_son_exactamente_las_del_diseno` and `test_las_siete_sirven_filas_en_la_siembra` to `test_todas_sirven_filas_en_la_siembra`.

(e) In `tests/db/test_descartes_vigentes_texto.py`, replace

```python
    def test_0023_es_la_ultima_que_define_v_cobertura(self):
        assert ultima_que_define_vista("v_cobertura") == MIGRACION
```

with

```python
    def test_0023_define_v_cobertura(self):
        # Fue la última en definirla hasta `0026` (S6b, 2026-09-25); lo que se
        # ata aquí es que la define, no que sea la última -- como `0022`.
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
```

Then remove `ultima_que_define_vista` from that file's import list, where it is now unused. Also change the docstring bullet `- **es la última migración que define \`v_cobertura\`**;` to `- **define \`v_cobertura\`** (fue la última hasta \`0026\`);`.

(f) In the feature file, change the step `And there are seven such views` to `And there are eight such views`. In `tests/bdd/test_metricas.py`, replace

```python
@then("there are seven such views")
def _entonces_siete(contexto):
```

with

```python
@then("there are eight such views")
def _entonces_ocho(contexto):
```

and in its body change `assert cuenta == 7 == len(contexto["definiciones"])` to `assert cuenta == 8 == len(contexto["definiciones"])`.

- [ ] **Step 3: Run them and see them fail**

Run: `uv run pytest -q -rs tests/db/test_procedimiento_texto.py tests/db/test_metricas.py tests/db/test_vistas.py tests/db/test_vistas_esquema.py tests/db/test_metricas_esquema.py tests/db/test_descartes_vigentes_texto.py tests/bdd/test_metricas.py`
Expected: FAIL. The text bindings fail (0026 has two statements), the metric tests fail with `UndefinedTable: relation "v_metrica_procedimiento" does not exist`, and the closed sets and the BDD count fail. `test_0023_define_v_cobertura` passes.

- [ ] **Step 4: Append the second half of `0026` with a script**

Save as `$TMPDIR/s6b_vistas.py` and run it once from the worktree root: `uv run python "$TMPDIR/s6b_vistas.py"`.

```python
"""Añade a `migraciones/0026_procedimiento.sql` las tres vistas de la tarea 3.

Los cuerpos de `v_adjudicacion` (`0014`) y `v_cobertura` (`0023`) se COPIAN
de sus ficheros, no se reescriben a mano: las ataduras de texto exigen que
sean esos cuerpos carácter por carácter más lo añadido.
"""

import sys
from pathlib import Path

sys.path.insert(0, ".")
from tests.apoyo.migracion_texto import sin_comentarios  # noqa: E402

DESTINO = Path("migraciones/0026_procedimiento.sql")


def sentencia(fichero: str, marca: str) -> str:
    """La sentencia cruda (comentarios incluidos) que empieza en la línea
    `marca` y acaba en la primera línea cuyo SQL sin comentarios termina en
    `;`. El `;` de dentro de un comentario (hay uno en `0014`) no corta."""
    crudo = Path("migraciones", fichero).read_text(encoding="utf-8")
    lineas = crudo.split("\n")
    limpias = sin_comentarios(crudo).split("\n")
    inicio = [i for i, linea in enumerate(lineas) if linea.startswith(marca)]
    assert len(inicio) == 1, (fichero, marca, inicio)
    fin = next(
        i for i in range(inicio[0], len(lineas)) if limpias[i].rstrip().endswith(";")
    )
    return "\n".join(lineas[inicio[0] : fin + 1])


LINEA_DOMINIO = (
    "       o.dominio_politica                   -- NULL = sin fila en `organo`; 0 = sin mapear"
)
LINEAS_NUEVAS = (
    "       o.dominio_politica,                  -- NULL = sin fila en `organo`; 0 = sin mapear\n"
    "       k.procedimiento_codigo,              -- `0026` (S6b): del anuncio, repetido en cada lote\n"
    "       k.procedimiento_raw,\n"
    "       k.tipo_contrato_codigo,\n"
    "       k.tipo_contrato_raw"
)

adjudicacion = sentencia("0014_vistas.sql", "CREATE VIEW v_adjudicacion AS")
assert adjudicacion.count(LINEA_DOMINIO) == 1, "la línea de dominio_politica de 0014 no es la esperada"
adjudicacion = adjudicacion.replace(
    "CREATE VIEW v_adjudicacion AS", "CREATE OR REPLACE VIEW v_adjudicacion AS", 1
).replace(LINEA_DOMINIO, LINEAS_NUEVAS, 1)

cobertura = sentencia("0023_descartes_vigentes.sql", "CREATE OR REPLACE VIEW v_cobertura")
assert cobertura.endswith(";"), cobertura[-40:]
cobertura = cobertura[:-1] + (
    "\n"
    "-- ------------------------------------ el procedimiento (0026, S6b)\n"
    "-- La compañera del NULO que `v_metrica_procedimiento` sirve como fila:\n"
    "-- lotes cuyo anuncio no publicó código de procedimiento.\n"
    "UNION ALL\n"
    "SELECT 'contratos', 'lote sin procedimiento', NULL,\n"
    "       count(*) FILTER (WHERE procedimiento_codigo IS NULL)::numeric,\n"
    "       count(*)::numeric,\n"
    "       'lotes vigentes (filas vigentes de contrato)'\n"
    "  FROM v_adjudicacion;"
)

BLOQUE = f"""
-- ## (f) Las tres vistas: `v_adjudicacion` lleva las cuatro columnas
--
-- `v_adjudicacion` es la superficie de servicio del BOE (`0014`) y la única
-- definición del predicado de la máscara (`adjudicatario_sin_clave`). Se
-- re-crea con su cuerpo de `0014` carácter por carácter y las cuatro
-- columnas nuevas AL FINAL, que es lo único que `CREATE OR REPLACE VIEW`
-- permite añadir: `v_cobertura` y las métricas dependen de ella por
-- posición de columna. `tests/db/test_procedimiento_texto.py` lo ata.

{adjudicacion}

-- ## (g) `v_cobertura`: una fila más, detrás
--
-- El cuerpo de `0023` carácter por carácter y una fila al final, como hicieron
-- `0021` y `0022`: 'lote sin procedimiento', por lotes vigentes. Su población
-- es la de 'contrato sin comprador' ("contratos vigentes"), dicha con el
-- nombre de su grano, que es el lote (diseño §7).

{cobertura}

-- ## (h) `v_metrica_procedimiento`, en la disciplina de `0019`
--
-- `libro` primero; una fila por `procedimiento_codigo`, y la fila NULA
-- también (la fuente no dio código: su compañera es la fila (g)); los
-- textos publicados bajo cada código, todos, sin elegir uno; `anuncios` y
-- `lotes` como recuentos, nunca "contratos"; `euros` y `euros_sin_clave`
-- (el dinero de lotes cuyo adjudicatario no tiene clave, que el predicado de
-- `v_adjudicacion` define). Ninguna cuota ni porcentaje: la mezcla se lee
-- como pares contra la suma de la columna, y las filas la particionan. Ninguna
-- cifra de cobertura propia (`tests/db/test_procedimiento_texto.py`).
-- Agrupa por el código y no por el texto: el texto es verbatim y puede
-- variar para un mismo código.

CREATE VIEW v_metrica_procedimiento AS
SELECT 'contratos'::text AS libro,
       procedimiento_codigo,
       string_agg(DISTINCT procedimiento_raw, ' | ' ORDER BY procedimiento_raw)
                                                          AS procedimientos_raw,
       count(DISTINCT documento_id)                       AS anuncios,
       count(*)                                           AS lotes,
       sum(importe_adjudicacion)                          AS euros,
       coalesce(sum(importe_adjudicacion) FILTER (WHERE adjudicatario_sin_clave), 0)
                                                          AS euros_sin_clave
  FROM v_adjudicacion
 GROUP BY procedimiento_codigo;
"""

actual = DESTINO.read_text(encoding="utf-8")
assert "v_metrica_procedimiento" not in sin_comentarios(actual), "el bloque ya está en 0026"
DESTINO.write_text(actual.rstrip("\n") + "\n" + BLOQUE, encoding="utf-8")
print(f"añadidas las tres vistas a {DESTINO}")
```

The planner ran this script against a scratch copy of `migraciones/` on 2026-09-25 and applied the result to a throwaway `postgres:16-alpine` container. It checked that:
- `v_adjudicacion` gains the four columns at the end;
- the seeded metric rows are exactly those in Step 2(a);
- the `v_cobertura` row reads 1/5 on a five-row seed;
- the text guards' two comparisons both hold;
- `constraints_que_mencionan(0026, "*") == {"v_adjudicacion"}`, so `tests/dominio/test_mascara.py` stays green without edits.

Open `0026` after running the script. The `v_adjudicacion` block must start `CREATE OR REPLACE VIEW v_adjudicacion AS`, and the file must end with `GROUP BY procedimiento_codigo;`.

- [ ] **Step 5: Run the task's tests and the neighbours**

Run: `uv run pytest -q -rs tests/db/test_procedimiento_texto.py tests/db/test_metricas.py tests/db/test_metricas_texto.py tests/db/test_metricas_nif_adjudicatario_texto.py tests/db/test_vistas.py tests/db/test_vistas_esquema.py tests/db/test_metricas_esquema.py tests/db/test_descartes_vigentes_texto.py tests/db/test_retiradas_texto.py tests/db/test_cola_texto.py tests/dominio/test_mascara.py tests/bdd/test_metricas.py tests/bdd/test_vistas.py tests/comandos/test_metricas.py tests/comandos/test_ficha.py tests/comandos/test_cobertura.py`
Expected: all PASS. `tests/comandos/test_metricas.py` still expects seven blocks and passes, because `metricas.py` does not list the new view until Task 5.

- [ ] **Step 6: Mutation checks** (all on `migraciones/0026_procedimiento.sql`)

| # | old → new | test that must fail |
|---|---|---|
| 4a | ` GROUP BY procedimiento_codigo;` → ` GROUP BY procedimiento_codigo, procedimiento_raw;` | `test_cada_codigo_una_fila_y_la_nula_tambien`, `test_agrupa_por_el_codigo_y_no_por_el_texto` |
| 4b | `count(DISTINCT documento_id)                       AS anuncios` → `count(documento_id)                                AS anuncios` | `test_cada_codigo_una_fila_y_la_nula_tambien` (code `3` reads 2 anuncios) |
| 4c | `  FROM v_adjudicacion\n GROUP BY procedimiento_codigo;` → `  FROM v_adjudicacion\n WHERE procedimiento_codigo IS NOT NULL\n GROUP BY procedimiento_codigo;` | `test_cada_codigo_una_fila_y_la_nula_tambien`, `test_la_fixtura_entera_desde_el_parser` |
| 4d | `       k.tipo_contrato_codigo,\n       k.tipo_contrato_raw` → `       k.tipo_contrato_codigo` | `test_es_el_cuerpo_de_0014_con_las_cuatro_al_final`, `TestVAdjudicacionColumnas::test_el_conjunto_de_columnas_es_exactamente_el_del_diseno` |
| 4e | `'comprador sin fila en organo', NULL,` → `'comprador sin fila en organo ', NULL,` (a row copied from `0023`) | `test_el_cuerpo_de_0023_es_el_principio_del_de_0026` |
| 4f | `                                                          AS euros_sin_clave` → `                                                          AS euros_sin_clave,\n       count(*) FILTER (WHERE procedimiento_codigo IS NULL) AS sin_codigo` | `test_ningun_filter_sobre_un_nulo` |
| 4g | `SELECT 'contratos', 'lote sin procedimiento', NULL,` → `SELECT 'contratos', 'lote sin procedimento', NULL,` | `test_un_lote_sin_procedimiento_tiene_su_propia_companera`, `test_lo_anadido_es_la_fila_lote_sin_procedimiento_y_nada_mas` |

Multi-line mutations (4c, 4d, 4f) need `$'…\n…'` quoting in the recipe's arguments, or a small Python heredoc with the literal strings. The recipe refuses anything but exactly one occurrence. The planner checked on the generated file that every anchor in this table occurs exactly once.

- [ ] **Step 7: Commit**

```bash
git add migraciones/0026_procedimiento.sql tests/db/test_procedimiento_texto.py tests/db/test_metricas.py tests/db/test_vistas.py tests/db/test_vistas_esquema.py tests/db/test_metricas_esquema.py tests/db/test_descartes_vigentes_texto.py tests/bdd/features/unidades/unidad-p7-ninguna-metrica-sin-sus-companeras.feature tests/bdd/test_metricas.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 3: 0026 re-crea v_adjudicacion con las cuatro columnas al final (su cuerpo de 0014, generado y atado por texto), añade a v_cobertura la fila 'lote sin procedimiento' detrás del cuerpo de 0023, y crea v_metrica_procedimiento: libro primero, una fila por código y la nula también, anuncios y lotes y nunca contratos, euros y euros_sin_clave, sin cuota ni cifra de cobertura propia. Sobre la fixtura: 1 Abierto 23 anuncios/24 lotes, 3 Negociado sin publicidad 3/3, sin código 3/3

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: The double-pending quarantine: verified, then fixed in the reporting (§7)

§7 of the design says: *"Quarantine rows may double (to verify with a test)."*
- `contrato_cuarentena_grano` includes `parser_version`.
- `marcar_cuarentena_resuelta` closes a row only when a later pass **writes** the announcement.

So an announcement that `/3` quarantined and `/4` still cannot parse keeps two pending rows. The run counts it once, but two readers count rows:
- `db/contratos.cuarentena_pendiente` feeds the report of `proyeccion_boe` (`_main_una_ventana` and `cuarentena_del_rango`), so the report names the announcement twice.
- `v_cobertura`'s `contratos · cuarentena` reads 2/30, where 29 announcements were attempted.

**The controller's ruling (2026-09-25, delegated by the owner): fix it in the reporting, not in the data.**
- Both readers count each distinct `(ventana, documento_id)` once, whatever the number of parser versions.
- Pending rows stay exactly as they are: no row is closed, and the history is kept.
- Nothing in `poner_en_cuarentena`, `marcar_cuarentena_resuelta` or the grain changes.

This task runs **after Task 3** because it edits the `v_cobertura` statement that Task 3 generated into `0026`.

**Files:**
- Modify: `migraciones/0026_procedimiento.sql` (the two pending counts in the `contratos · cuarentena` row; one comment paragraph in section (g))
- Modify: `src/boe_agent/db/contratos.py` (`cuarentena_pendiente`)
- Modify: `tests/comandos/test_proyeccion_boe.py` (add `from decimal import Decimal` to the imports; one class at the end)
- Modify: `tests/db/test_contratos.py` (`test_otra_version_del_parser_sobre_el_mismo_anuncio_deja_su_propia_anotacion`)
- Modify: `tests/db/test_procedimiento_texto.py` (the `v_cobertura` bindings learn the one changed expression)

**Interfaces:**
- Consumes: Task 2's `proyectar_ventana`; Task 3's `0026` and `tests/db/test_procedimiento_texto.py`.
- Produces: `cuarentena_pendiente(conn, ventana) -> list[tuple[str, str, str]]`, which now returns **one** `(documento_id, invariante, detalle)` per `documento_id`, taken from its most recent row (`id DESC`) and ordered by `documento_id`.

- [ ] **Step 1: Write the failing tests**

(a) Append to `tests/comandos/test_proyeccion_boe.py`:

```python
@pytest.mark.db
class TestUnCambioDelParserSobreUnAnuncioQueSigueRoto:
    """§7 de la propuesta S6b, y la decisión del controlador del 2026-09-25:
    se arregla en lo que se INFORMA, no en los datos.

    `contrato_cuarentena_grano` lleva `parser_version` a propósito (`0010`:
    que la versión nueva también lo rechace es un hecho distinto), y
    `marcar_cuarentena_resuelta` sólo cierra cuando una pasada ESCRIBE el
    anuncio. Así que un anuncio que `/3` dejó en cuarentena y `/4` tampoco
    entiende queda con DOS filas pendientes, y las dos se conservan. Lo que
    no puede pasar es que el parte lo nombre dos veces ni que `v_cobertura`
    cuente dos anuncios intentados donde hay uno."""

    def _dos_pasadas(self, conn, monkeypatch):
        def romper(identificador, texto):
            if identificador == "BOE-B-2025-8960":
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        monkeypatch.setattr(anuncios, "PARSER_VERSION", "anuncios_l1/3")
        primera = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        monkeypatch.undo()
        segunda = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        return primera, segunda

    def test_las_dos_filas_se_conservan_pendientes(self, conn, monkeypatch):
        # Los datos no se tocan: ninguna fila se cierra, la historia queda.
        primera, segunda = self._dos_pasadas(conn, monkeypatch)
        assert (primera.cuarentenados, segunda.cuarentenados) == (1, 1)
        assert (primera.reabiertas, segunda.reabiertas) == (0, 0)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT documento_id, parser_version, resuelta_en FROM contrato_cuarentena"
                " ORDER BY parser_version"
            )
            assert cur.fetchall() == [
                ("BOE-B-2025-8960", "anuncios_l1/3", None),
                ("BOE-B-2025-8960", anuncios.PARSER_VERSION, None),
            ]

    def test_v_cobertura_cuenta_el_anuncio_una_vez(self, conn, monkeypatch):
        # 28 anuncios con contrato vigente + 1 anuncio en cuarentena = 29, las
        # 29 formalizaciones del día. Antes del arreglo: 2/30.
        self._dos_pasadas(conn, monkeypatch)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT numerador, denominador FROM v_cobertura"
                " WHERE libro = 'contratos' AND figura = 'cuarentena'"
                "   AND ventana IS NULL"
            )
            assert cur.fetchall() == [(Decimal("1"), Decimal("29"))]

    def test_el_parte_nombra_el_anuncio_una_vez(self, conn, monkeypatch):
        # El de la versión que corrió la última: su detalle es el de hoy.
        self._dos_pasadas(conn, monkeypatch)
        assert [fila[0] for fila in contratos.cuarentena_pendiente(conn, VENTANA)] == [
            "BOE-B-2025-8960",
        ]
        assert [fila[1] for fila in proyeccion_boe.cuarentena_del_rango(conn, [VENTANA])] == [
            "BOE-B-2025-8960",
        ]
```

(b) In `tests/db/test_contratos.py`, replace the end of `test_otra_version_del_parser_sobre_el_mismo_anuncio_deja_su_propia_anotacion`:

```python
        assert len(contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)) == 2
```

with

```python
        # La anotación es suya: dos filas pendientes, las dos conservadas...
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
            )
            assert cur.fetchone()[0] == 2
        # ...pero el parte nombra anuncios, y éste es uno (S6b, §7, decisión
        # del controlador del 2026-09-25).
        assert len(contratos.cuarentena_pendiente(conn, VENTANA_CUARENTENA)) == 1
```

(c) In `tests/db/test_procedimiento_texto.py`, after `COLUMNAS_NUEVAS`, add

```python
#: La única expresión del cuerpo de `0023` que `0026` cambia: las dos
#: cuentas de cuarentena pendiente de `contratos`, que pasan de filas a
#: anuncios (S6b, §7; decisión del controlador del 2026-09-25).
PENDIENTES_0023 = "count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
PENDIENTES_0026 = (
    "count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena"
    " WHERE resuelta_en IS NULL"
)
```

In `TestVCoberturaSoloAnadeUnaFila`, replace `_nueva` with

```python
    def _nueva(self) -> str:
        """El cuerpo de `0026` con las dos cuentas de cuarentena devueltas a
        su forma de `0023`: lo demás tiene que ser `0023` carácter a carácter."""
        return cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura").replace(
            PENDIENTES_0026, PENDIENTES_0023
        )
```

and add to the class

```python
    def test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_filas(self):
        cuerpo = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert cuerpo.count(PENDIENTES_0026) == 2, "numerador y denominador"
        assert PENDIENTES_0023 not in cuerpo
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q -rs tests/comandos/test_proyeccion_boe.py -k SigueRoto`, then `uv run pytest -q -rs tests/db/test_contratos.py tests/db/test_procedimiento_texto.py` (a `-k` would filter the other files too).

Expected:
- `test_las_dos_filas_se_conservan_pendientes` PASSES: it pins the data, which must not change.
- `test_v_cobertura_cuenta_el_anuncio_una_vez` FAILS reading `[(Decimal('2'), Decimal('30'))]`.
- `test_el_parte_nombra_el_anuncio_una_vez` FAILS with the announcement named twice.
- `test_otra_version_…` FAILS with 2 ≠ 1.
- `test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_filas` FAILS.

If any figure differs from these, stop and report it instead of adjusting the assertions: a different figure is a finding about §7.

- [ ] **Step 3: Fix `v_cobertura` in `0026`**

Run once from the worktree root:

```bash
uv run python - <<'EOF'
from pathlib import Path

p = Path("migraciones/0026_procedimiento.sql")
t = p.read_text(encoding="utf-8")
viejo = "count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
nuevo = "count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena WHERE resuelta_en IS NULL"
assert t.count(viejo) == 2, t.count(viejo)
t = t.replace(viejo, nuevo)
ancla = "-- nombre de su grano, que es el lote (diseño §7).\n"
assert t.count(ancla) == 1
t = t.replace(ancla, ancla + (
    "--\n"
    "-- Y cambia UNA expresión del cuerpo de `0023`, dos veces: la fila\n"
    "-- `contratos · cuarentena` cuenta anuncios pendientes, cada `(ventana,\n"
    "-- documento_id)` una vez, y no filas. `contrato_cuarentena_grano` lleva\n"
    "-- `parser_version`, así que un anuncio que dos versiones del parser no\n"
    "-- entienden tiene dos filas pendientes; las dos se conservan (son la\n"
    "-- historia), pero su población se llama \"anuncios del BOE intentados\" y\n"
    "-- contarlas como dos anuncios la inflaba: 2/30 donde se intentaron 29\n"
    "-- (§7 del diseño; decisión del controlador del 2026-09-25: se arregla en\n"
    "-- lo que se informa, no en los datos).\n"
), 1)
p.write_text(t, encoding="utf-8")
print("0026: cuarentena de contratos por anuncio")
EOF
```

`count(DISTINCT (ventana, documento_id))` counts distinct row values. The planner checked it on a throwaway `postgres:16-alpine` on 2026-09-25: three pending rows over `(a, x)`, `(a, x)` and `(b, x)` count 2.

- [ ] **Step 4: Fix the report** (`src/boe_agent/db/contratos.py`)

Replace `cuarentena_pendiente` with:

```python
def cuarentena_pendiente(conn, ventana: str) -> list[tuple]:
    """Los anuncios con cuarentena pendiente en `ventana`, UNO por
    `documento_id`: `(documento_id, invariante, detalle)` de su fila más
    reciente, ordenados por identificador. Sólo lee.

    Por qué uno y no una fila por fila: `contrato_cuarentena_grano` lleva
    `parser_version`, así que un anuncio que dos versiones del parser no
    entienden tiene dos filas pendientes, y las dos se conservan -- son la
    historia, y nada aquí las cierra. Pero el parte nombra anuncios rotos, y
    nombrar el mismo dos veces es contar dos donde hay uno (S6b, §7;
    decisión del controlador del 2026-09-25: se arregla en lo que se informa,
    no en los datos). La más reciente (`id DESC`) es la de la versión que
    corrió la última, y su `detalle` es el de hoy."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (documento_id) documento_id, invariante, detalle"
            f" FROM {TABLA_CUARENTENA}"
            " WHERE ventana = %s AND resuelta_en IS NULL"
            " ORDER BY documento_id, id DESC",
            (ventana,),
        )
        return cur.fetchall()
```

Its three callers need no change: `proyectar_ventana` builds a set from it, and `_main_una_ventana` and `cuarentena_del_rango` print what it returns. The planner verified `DISTINCT ON (documento_id) … ORDER BY documento_id, id DESC` on the same throwaway container.

- [ ] **Step 5: Run the task's tests and the neighbours**

Run: `uv run pytest -q -rs tests/comandos/test_proyeccion_boe.py tests/db/test_contratos.py tests/db/test_procedimiento_texto.py tests/db/test_vistas.py tests/bdd/test_bdd_unidad_8.py tests/bdd/test_vistas.py tests/comandos/test_cobertura.py tests/comandos/test_ficha.py`
Expected: all PASS, including the reopening tests (`TestElAnuncioQueSeArreglaYVuelveARomperse`, `test_lo_que_se_dio_por_arreglado_y_se_vuelve_a_romper_regresa_al_parte`): each has one row per announcement.

- [ ] **Step 6: Mutation checks**

| # | file | old → new | test that must fail |
|---|---|---|---|
| 4a | `migraciones/0026_procedimiento.sql` | `       (SELECT count(DISTINCT (ventana, documento_id)) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,` → `       (SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL)::numeric,` (the numerator only) | `test_v_cobertura_cuenta_el_anuncio_una_vez` (reads 2/29), `test_la_cuarentena_de_contratos_cuenta_anuncios_y_no_filas` |
| 4b | `src/boe_agent/db/contratos.py` | `"SELECT DISTINCT ON (documento_id) documento_id, invariante, detalle"` → `"SELECT documento_id, invariante, detalle"` | `test_el_parte_nombra_el_anuncio_una_vez`, `test_otra_version_del_parser_sobre_el_mismo_anuncio_deja_su_propia_anotacion` |
| 4c | same | `" ORDER BY documento_id, id DESC",` → `" ORDER BY documento_id, id",` | none is expected to fail: this picks the older row's detail. Record whether it stays green. That tells the reviewer the choice of row is unpinned (acceptable, because both rows name the same announcement and invariant). |

- [ ] **Step 7: Commit**

```bash
git add migraciones/0026_procedimiento.sql src/boe_agent/db/contratos.py tests/comandos/test_proyeccion_boe.py tests/db/test_contratos.py tests/db/test_procedimiento_texto.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 4: la duda del §7, verificada y arreglada en lo que se informa -- un anuncio que anuncios_l1/3 dejó en cuarentena y anuncios_l1/4 tampoco entiende conserva sus dos filas pendientes, pero v_cobertura (0026) cuenta cada (ventana, documento_id) una vez, 1/29 donde decía 2/30, y cuarentena_pendiente, que alimenta el parte de proyeccion_boe, lo nombra una vez (decisión del controlador del 2026-09-25)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: `metricas` prints the mix instead of `no computable:`

**Files:**
- Modify: `src/boe_agent/comandos/metricas.py`
- Modify: `tests/comandos/test_metricas.py`
- Modify: `tests/bdd/test_metricas.py` (the block count)

**Interfaces:**
- Consumes: Task 3's `v_metrica_procedimiento` and the `v_cobertura` row.
- Produces: `metricas.VISTAS` with eight names, the last being `"v_metrica_procedimiento"`, and `NO_COMPUTABLES` with three lines.

- [ ] **Step 1: Write the failing tests** (`tests/comandos/test_metricas.py`)

(a) Append `("v_metrica_procedimiento", ("contratos",)),` to `ESPERADO`. In the module docstring, change `siete cabeceras` to `ocho cabeceras` and `las cuatro ausencias` to `las tres ausencias`.

(b) Rename `test_las_siete_cabeceras_en_orden_con_su_libro` to `test_las_cabeceras_en_orden_con_su_libro`. Replace `test_las_cuatro_ausencias_nombradas` with:

```python
    def test_las_tres_ausencias_nombradas(self, sembrada, capsys):
        # S6b quitó "mezcla de procedimientos": ahora es una vista.
        lineas = _ejecutar(capsys)
        ausencias = [l for l in lineas if l.startswith("no computable: ")]
        assert [a.split(" — ")[0] for a in ausencias] == [
            "no computable: finalidad",
            "no computable: lotes desiertos",
            "no computable: ruta de concesión",
        ]
        assert all(len(a.split(" — ")[1]) > 10 for a in ausencias)
        assert "P4/P5" in ausencias[2]
        assert not any("procedimiento" in l for l in ausencias)
```

(c) Add to `TestElInforme`:

```python
    def test_la_mezcla_de_procedimientos_sale_con_sus_filas_y_su_companera(
        self, conn, capsys
    ):
        # S6b. Una fila por código y la nula como `-`; y entre las compañeras
        # de `contratos`, la de la fila nula, como par.
        _sembrar_contratos(
            conn,
            [
                {"procedimiento_codigo": "3", "procedimiento_raw": "Negociado sin publicidad",
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
                {"procedimiento_codigo": None, "procedimiento_raw": None,
                 "tipo_contrato_codigo": None, "tipo_contrato_raw": None},
            ],
        )
        conn.commit()
        bloque = next(
            b for b in _bloques(_ejecutar(capsys))
            if b[0].startswith("## v_metrica_procedimiento ")
        )
        assert bloque[0] == "## v_metrica_procedimiento [contratos] (2 filas)"
        assert "   3 · Negociado sin publicidad · 1 · 1 · 1000.00 · 0" in bloque
        assert "   - · - · 1 · 1 · 1000.00 · 0" in bloque
        assert (
            "   lote sin procedimiento: 1/2 = 50.000%  "
            "[lotes vigentes (filas vigentes de contrato)]"
        ) in _companeras(bloque, "contratos")
```

(d) In `tests/bdd/test_metricas.py`, `_entonces_companeras`: change `assert len(bloques) == 7, …` to `assert len(bloques) == 8, …`.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q -rs tests/comandos/test_metricas.py tests/bdd/test_metricas.py`
Expected: FAIL on the headers, on the absences (four lines, not three), on the new test (`StopIteration`: no such block) and on the BDD count (7).

- [ ] **Step 3: Implement** (`src/boe_agent/comandos/metricas.py`)

(a) Module docstring: `imprime las siete vistas` → `imprime las ocho vistas`. `_main`'s docstring: `Lee las siete vistas` → `Lee las ocho vistas`. The `TABLAS_EXIGIDAS` comment: `#: Las siete vistas, …` → `#: Las vistas, …`.

(b) Append `"v_metrica_procedimiento",` to `VISTAS`, after `"v_metrica_solapamiento",`, with the comment `# S6b (\`0026\`): la mezcla de procedimientos.`

(c) In `LIBROS`, add `"v_metrica_procedimiento": ("contratos",),`.

(d) In `COLUMNAS`, add

```python
    "v_metrica_procedimiento": (
        ("procedimiento_codigo", "procedimientos_raw", "anuncios", "lotes", "euros",
         "euros_sin_clave"), "procedimiento_codigo"),
```

(e) In `NO_COMPUTABLES`, delete the two lines of the `"no computable: mezcla de procedimientos — …"` entry. Above the tuple, add the comment `#: S6b (2026-09-25) quitó "mezcla de procedimientos": es \`v_metrica_procedimiento\`.`

- [ ] **Step 4: Run the task's tests**

Run: `uv run pytest -q -rs tests/comandos/test_metricas.py tests/bdd/test_metricas.py tests/db/test_metricas_esquema.py`
Expected: all PASS.

- [ ] **Step 5: Mutation checks**

| # | file | old → new | test that must fail |
|---|---|---|---|
| 5a | `src/boe_agent/comandos/metricas.py` | `    "v_metrica_procedimiento",  # S6b` → `    # "v_metrica_procedimiento",  # S6b` | `test_las_cabeceras_en_orden_con_su_libro`, `test_la_mezcla_de_procedimientos_sale_con_sus_filas_y_su_companera` |
| 5b | same | `NO_COMPUTABLES = (` → `NO_COMPUTABLES = (\n    "no computable: mezcla de procedimientos — x (S8 §4.2)",` | `test_las_tres_ausencias_nombradas` |

If 5a's anchor differs because of how you wrote the comment, use the exact line as it stands in the file.

- [ ] **Step 6: Commit**

```bash
git add src/boe_agent/comandos/metricas.py tests/comandos/test_metricas.py tests/bdd/test_metricas.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 5: metricas imprime v_metrica_procedimiento con sus compañeras de contratos, entre ellas 'lote sin procedimiento', y la línea 'no computable: mezcla de procedimientos' desaparece; quedan tres ausencias

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Documentation, the read-only check and the full suite

**Files:**
- Modify: `PROGRESS.md` (a new §36 **above** `## 35. Unit P5 …`, the header `State:` paragraph, the `Test suite:` line)
- Modify: `AGENTS.md` (line 13, the migration state)
- Modify: `docs/superpowers/specs/estado-actual.md` (Built row; an unapplied-`0026` paragraph)
- Modify: `docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md` (a dated note under §S6)
- Modify: `docs/superpowers/specs/storage/01-model.md` (the `contrato` sketch and a dated note)
- Modify: `docs/superpowers/specs/postproceso/04-metricas.md` (a dated note under *Contracts — BOE*)
- Modify: `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (a dated note under §P7)
- Modify: `docs/superpowers/specs/hechos-medidos.md` (a new section)
- Modify: `docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md` (a one-line built note under the approval block)

`arquitectura.md` needs nothing: no entry point, layer or module is added. Confirm with `grep -n "proyeccion_boe\|v_metrica\|anuncios_l1" docs/superpowers/specs/arquitectura.md`: it only lists the entry points, which do not change.

- [ ] **Step 1: The read-only check on 5433.** Use `psycopg.connect("postgresql://boe:boe@localhost:5433/boe")` with `conn.read_only = True`, run only these statements, then `rollback()` and `close()`:
  - `SELECT count(*) FROM migracion` (expect 25: `0026` is not there);
  - `SELECT parser_version, count(*) FROM contrato WHERE valid_to IS NULL GROUP BY 1` (expect `[('anuncios_l1/3', 7)]`);
  - `SELECT count(*) FROM contrato_cuarentena WHERE resuelta_en IS NULL` (expect 0: the §7 double cannot occur there today).

  Quote the outputs in §36. If any differs, report it and do not write the docs as if it matched.

- [ ] **Step 2: The full suite, fresh, in the foreground**, as the Global Constraints say: two calls, `timeout: 600000` each. Add the counts. Expect the baseline 2,948 plus the tests this plan added, 11 deselected and 1 xfailed. Also run `grep -rn 'if __name__ == "__main__"' src/ | wc -l`, which must still read 18.

- [ ] **Step 3: `PROGRESS.md` §36**, inserted directly above `## 35. Unit P5 — …`:

  ```markdown
  ## 36. Unit S6b — "The award procedure on `contrato`". Built 2026-09-25

  Approved by the owner on 2026-09-25 (§35, decision 4: "now, whole unit"). Design:
  [`docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md`](docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md);
  plan: `docs/superpowers/plans/2026-09-25-unidad-s6b-procedimiento.md`. **Zero live
  requests; zero writes to 5433.**
  ```

  Then the following paragraphs, each short and in this order:

  1. **What it stores.**
     - `contrato` gains `procedimiento_codigo`, `procedimiento_raw`, `tipo_contrato_codigo` and `tipo_contrato_raw`, read from `<analisis>` as published.
     - An empty `codigo=""` becomes `NULL`.
     - Each column is `NULL` or not empty, with no CHECK on the code.
     - `fila_hash` covers them, and `PARSER_VERSION` is `anuncios_l1/4`.
     - Decision 16's two closed sets widened by exactly these four names, with a dated note in `00-decisions.md`.
  2. **`reparseado`.**
     - The rule is `fetched_at <= valid_from`: `contrato` has no `content_hash`, so L0's observation time stands in for it.
     - A source correction still wins when both change.
     - `proyeccion_boe` reports `reparseados` in the day line, the one-window line and the range summary.
  3. **The metric.**
     - `v_metrica_procedimiento`, reading `v_adjudicacion`, which `0026` re-creates with the four columns at the end.
     - One `v_cobertura` row, `lote sin procedimiento`.
     - `metricas` prints the view and drops `no computable: mezcla de procedimientos`.
     - On the fixture (30 rows): `1 Abierto` 23 anuncios / 24 lotes / 8,416,946.95 €, `3 Negociado sin publicidad` 3 / 3 / 155,048.60 €, no code 3 / 3 / 219,672.60 €.
  4. **§7's quarantine question: verified, then fixed in the reporting.**
     - An announcement that `/3` quarantined and `/4` still cannot parse keeps two pending rows. Both are kept: nothing is closed.
     - The controller's ruling (2026-09-25, delegated by the owner) moved the fix into what is reported. `v_cobertura`'s `contratos · cuarentena` counts each distinct `(ventana, documento_id)` once and reads 1/29 where it read 2/30. `cuarentena_pendiente`, which feeds `proyeccion_boe`'s report, names the announcement once.
     - Pinned by `TestUnCambioDelParserSobreUnAnuncioQueSigueRoto`.
     - 5433 has 0 pending rows today (Step 1).
  5. **5433, the owner's call.**
     - `0026` is **written and unapplied on 5433**. The first writing command there applies and freezes it; the natural one is `proyeccion_boe 2025-01-15`.
     - That run is expected to re-version the 7 current rows as `reparseados`, with 0 corrected. This is expected, not measured: nothing ran there.
     - Until then, `metricas` exits 2 on 5433, naming `v_metrica_procedimiento`, like P7 before `0019` was applied.
     - Quote Step 1's three outputs.
  6. The commits: `git log --format='| \`%h\` | %s |' --reverse main..HEAD` under `### What was built` with a `| commit | subject |` header.
  7. `### Test suite` with Step 2's figures.

- [ ] **Step 4: The `PROGRESS.md` header.** Append to the `State:` paragraph, after the §35 parenthetical:

  `*(2026-09-25: **unit S6b built** — the award procedure and contract type on `contrato` (four raw columns from `<analisis>`, `anuncios_l1/4`), a `reparseado` outcome in `proyeccion_boe`, and `v_metrica_procedimiento` in place of P7's `no computable:` line; migration `0026` **written, unapplied on 5433**. §36.)*`

  Change the `Test suite:` line's leading figure to Step 2's, and prepend to its history `N with S6b, §36 — M tests added;`, using the real N and M.

- [ ] **Step 5: The other documents.**
  - `AGENTS.md` line 13: replace `so **0001–0025 are frozen** and the next migration is \`0026\`` with `so **0001–0025 are frozen**; \`0026\` (S6b, the award procedure on \`contrato\` and \`v_metrica_procedimiento\`) is written and unapplied there, and \`0027\` is reserved for P5b`.
  - `estado-actual.md`:
    - Add after the P5 row: `| S6b | the award procedure and contract type | migration \`0026\`: four raw columns on \`contrato\`, \`v_adjudicacion\` carries them, \`v_metrica_procedimiento\`, the \`v_cobertura\` row \`lote sin procedimiento\`; \`parseo/anuncios.py\` at \`anuncios_l1/4\`; \`proyeccion_boe\` reports \`reparseados\` |`.
    - After the `0025_metricas_nif_adjudicatario.sql` paragraph, add: **`0026_procedimiento.sql` (S6b) was written 2026-09-25 and is unapplied on 5433.** The first writing command there applies and freezes it (the intended one is `proyeccion_boe 2025-01-15`, which then re-versions the 7 current contracts as `reparseados`). Until then `metricas` exits 2 there, naming `v_metrica_procedimiento`. `PROGRESS.md` §36.
  - `storage/IMPLEMENTATION-ORDER.md`, under §S6 after the existing note: `> *2026-09-25, unit S6b ([design](../2026-09-25-unidad-s6b-procedimiento-propuesta.md)): \`contrato\` gains the award procedure and the contract type, code and label as published (\`0026\`); a parser bump now re-versions as \`reparseado\`, not as a source correction. \`PROGRESS.md\` §36.*`
  - `storage/01-model.md`:
    - In the `contrato` sketch, add four lines after `departamento_raw`: `procedimiento_codigo   text               NULLABLE  (0026, unit S6b) -- <analisis>/<procedimiento codigo>`, `procedimiento_raw      text               NULLABLE  (0026)`, `tipo_contrato_codigo   text               NULLABLE  (0026) -- <analisis>/<tipo codigo>`, `tipo_contrato_raw      text               NULLABLE  (0026)`. Change the header comment to `-- migraciones/0010_l1_contratos.sql + 0013_organos.sql + 0026_procedimiento.sql`.
    - After the paragraph that lists `modalidad`, `procedimiento`, `cpv`, …, add: `> *2026-09-25, unit S6b: \`procedimiento\` has columns now (code and label), and so does the contract type (\`<tipo>\`), from \`0026\`. The others in that list still have none.*`
  - `postproceso/04-metricas.md`, after the P7 note under *Contracts — BOE*: `*Note 2026-09-25 (S6b): procedure mix is built as \`v_metrica_procedimiento\` — one row per \`procedimiento_codigo\` including the NULL one, \`anuncios\` and \`lotes\` (never "contratos"), \`euros\` and \`euros_sin_clave\`, no share column; its companion is \`v_cobertura\`'s \`lote sin procedimiento\`. The mix shows which procedure was used, never why: lawful grounds for *negociado sin publicidad* exist, and no view renders a verdict. Deserted lots stay \`no computable:\`.*`
  - `postproceso/IMPLEMENTATION-ORDER.md`, under §P7 after the P7b note: `> *2026-09-25, unit S6b ([design](../2026-09-25-unidad-s6b-procedimiento-propuesta.md)): an eighth metric view, \`v_metrica_procedimiento\`, replaces the \`no computable: mezcla de procedimientos\` line; \`0026\`.*`
  - `hechos-medidos.md`: append a section `## BOE award procedure and contract type — measured 2026-09-25 (unit S6b)`. Its facts:
    - fixture, 30 rows from 29 formalizaciones: procedure `1` 24, `3` 3, empty 3; type `2` 23, `1` 6, `3` 1;
    - 5433, the 18 announcements of 2025-01-15 (design §1): procedure `1 Abierto` 15, `3 Negociado sin publicidad` 1, empty 2; type `2 Servicios` 11, `1 Suministros` 6, `3 Obras` 1;
    - the one negociado-sin-publicidad contract on 5433 is BOE-B-2025-949 lot 2, €2,157,000.00, 86.6 % of that day's €2,491,588.51.

    Mark the 5433 figures as the design's read-only measurement.
  - The proposal: under the approval block, add `> **Built 2026-09-25** (\`PROGRESS.md\` §36; plan \`docs/superpowers/plans/2026-09-25-unidad-s6b-procedimiento.md\`).`

- [ ] **Step 6: Commit**

```bash
git add PROGRESS.md AGENTS.md docs/superpowers/specs/estado-actual.md docs/superpowers/specs/storage/IMPLEMENTATION-ORDER.md docs/superpowers/specs/storage/01-model.md docs/superpowers/specs/postproceso/04-metricas.md docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md docs/superpowers/specs/hechos-medidos.md docs/superpowers/specs/2026-09-25-unidad-s6b-procedimiento-propuesta.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "S6b, tarea 6: documentación. PROGRESS §36 (0026 escrita y sin aplicar en 5433; la duda del §7 verificada y arreglada en lo que se informa), estado-actual, AGENTS, los dos IMPLEMENTATION-ORDER, 01-model, 04-metricas y hechos-medidos

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Self-review (the planner's, 2026-09-25)

**Spec coverage.**
- §2 columns, CHECKs and the `codigo=""` → `NULL` rule: Task 1.
- Parser, `Contrato`, `fila_hash` and `/4`: Task 1.
- Re-projection: Task 2 counts it. Running it on 5433 is the owner's (Task 6).
- The metric view and the `v_cobertura` row: Task 3. `metricas.py`: Task 5.
- §4 guards:
  - closed sets plus the dated note: Task 1;
  - empty code → `NULL`: Task 1;
  - `fila_hash` mutation: Task 1, 1c;
  - no coverage figure of its own: Task 3 text bindings.
- §7:
  - `reparseado`: Task 2;
  - the quarantine test, and its reporting fix per the controller's ruling: Task 4;
  - `lotes` / `anuncios` and grouping by code: Task 3 behaviour and text bindings.
- Approval point 4 (raw, no mapping, no CHECK on the code): Task 1, 1f. Approval point 2 (the contract type): Tasks 1 and 3.
- §3 (not built): deserted lots stay `no computable:` (Task 5 test), and no ranking or verdict (the 04-metricas note).

**Where the design was silent or ambiguous against the code, and what this plan does.**
1. *"Stored bytes unchanged"*: `contrato` has no `content_hash`, so the plan uses L0's observation time against the current version's `valid_from`, and `guardar_contrato` gains a required `fetched_at`. Like the grant side, it calls a hash change on unchanged bytes `reparseado` even when `PARSER_VERSION` did not move, because that is still not a source correction.
2. The view needs the mask predicate, so `v_adjudicacion` is re-created with the four columns. That widens S8's closed column set as well, not only decision 16's two.
3. *"One row per (procedimiento_codigo, procedimiento)"* (§2) against *"groups by procedimiento_codigo"* (§7): grouped by code, with every label under it aggregated in `procedimientos_raw`.
4. Existing tests the change touches:
   - `test_descartes_vigentes_texto.py` pins `0023` as the last definer of `v_cobertura`; it is reworded as `0022`'s test was.
   - `test_contratos.py` monkeypatches `PARSER_VERSION` to `"anuncios_l1/4"` as "another version"; it moves to `/5`.
   - P7's `PROHIBIDOS` includes `v_cobertura`, so it is applied to the metric's body only, not to the whole file.

**Placeholder scan.** No TBD. Task 6's commit table and suite figures come from the commands named there.

**Type consistency.**
- `guardar_contrato(..., fetched_at=…)` is used in Tasks 2 and 4 and in `test_adjudicatarios.py`.
- `Resultado(…, reparseados=…)` is the last field, so positional construction elsewhere is unchanged.
- The column names match across `0026`, `Contrato`, the tests and `metricas.COLUMNAS`.
