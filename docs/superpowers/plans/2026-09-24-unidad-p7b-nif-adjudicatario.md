# Unit P7b — "One awardee identity in the metric views" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `v_metrica_concentracion_organo` and `v_metrica_solapamiento` identify a BOE awardee by `upper(nif_adjudicatario)`, like F1 (DF1-4) and P3b (`0024`) already do.

**Architecture:** Migration `0025` holds two `CREATE OR REPLACE VIEW` statements. Their bodies are `0019`'s, with `nif_adjudicatario` wrapped in `upper()` where it names the awardee. Nothing else changes.

**Tech Stack:** PostgreSQL 16, pytest with testcontainers (`db` marker), text bindings via `tests/apoyo/migracion_texto.py`.

**Spec:** `docs/superpowers/specs/2026-09-24-unidad-p7b-nif-adjudicatario-design.md` (criteria P7b-C1..C5 in §4).

## Global Constraints

- Work in the worktree `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/p7b` (branch `p7b-nif-adjudicatario`). Never `cd` to the main checkout. The `.venv` is CPython 3.12.13; use `uv run pytest ...`.
- Git: `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit ...`, adding files by explicit path. The message ends with exactly `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Subjects are in Spanish, `P7b, tarea N: …`.
- **Never edit `0001`–`0024`.** `0019` is frozen on 5433.
- **Never connect to 5433 except for the read-only check in Task 2**, and never apply a migration there. No live BDNS or BOE calls.
- Code and comments are in Spanish; docs are in English.
- Every new test must be shown to fail under its criterion's mutation. The migration is untracked until committed, so keep a `$TMPDIR` copy and restore it with `cp`, then `cmp`. Never use `git checkout --` on a file that holds uncommitted work. macOS `sed -i ''` can silently no-op, so confirm every mutation with `diff`.

---

### Task 1: `0025` and its tests

**Files:**
- Create: `migraciones/0025_metricas_nif_adjudicatario.sql`
- Create: `tests/db/test_metricas_nif_adjudicatario_texto.py`
- Modify: `tests/db/test_metricas.py` (two tests appended to `TestConcentracionPorOrgano` and `TestSolapamiento`)

- [ ] **Step 1: Write the behaviour tests** (append to `tests/db/test_metricas.py`)

In `TestConcentracionPorOrgano`:

```python
    def test_un_nif_en_minusculas_es_el_mismo_adjudicatario(self, conn):
        # P7b-C1. El parser del BOE no pasa el NIF a mayúsculas (DF1-4):
        # `b96863766` es `B96863766`. Mutación: quitar `upper()` en `0025`
        # -> tres adjudicatarios y otro hhi.
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("300")},
                {"nif_adjudicatario": "B96863766", "importe_adjudicacion": Decimal("100")},
                {"nif_adjudicatario": "b96863766", "importe_adjudicacion": Decimal("50")},
            ],
        )
        conn.commit()
        fila = _fila_unica(conn, "SELECT * FROM v_metrica_concentracion_organo")
        # hhi sobre {300, 150} de 450: (2/3)² + (1/3)² = 5/9 -> 5555.56.
        assert fila == (
            "contratos", "Q2826000H", 3, 2, Decimal("450"), Decimal("0"),
            Decimal("300"), Decimal("5555.56"),
        )
```

In `TestSolapamiento`:

```python
    def test_un_nif_en_minusculas_en_el_boe_se_encuentra_con_su_entidad(self, conn):
        # P7b-C2. Mutación: quitar `upper()` del SELECT o del GROUP BY de
        # `0025` -> la fila minúscula no se une a `entidad` o sale aparte.
        _sembrar_entidad(conn, "A08435356", "EMPRESA EN LOS DOS", "empresa")
        _sembrar_concesiones(
            conn,
            [_g(0, nif_beneficiario="A08435356", importe=Decimal("40"),
                ayuda_equivalente=Decimal("40"))],
        )
        _sembrar_contratos(
            conn,
            [
                {"nif_adjudicatario": "A08435356", "importe_adjudicacion": Decimal("1000")},
                {"nif_adjudicatario": "a08435356", "importe_adjudicacion": Decimal("7")},
            ],
        )
        conn.commit()
        assert _todo(conn, "SELECT * FROM v_metrica_solapamiento") == [
            ("contratos", "A08435356", 2, Decimal("1007"), 1, Decimal("40")),
        ]
```

Check the helper signatures before relying on them: `_g`, `_fila_unica`, `_sembrar_entidad`, `_todo`, `_sembrar_contratos` and `_sembrar_concesiones`. They are imported at the top of `tests/db/test_metricas.py` and used by the neighbouring tests. `_sembrar_contratos` numbers `documento_id` from `BOE-B-2025-9000` in each call, so one call per test is enough. If the HHI value from PostgreSQL's `numeric` rounding is not exactly `5555.56`, do not change the SQL. Compute the true value with a `SELECT round((2/3::numeric)^2 + (1/3::numeric)^2) ...` style check, report it, and only then fix the literal, with the computation in a comment.

- [ ] **Step 2: Write the text bindings**

Create `tests/db/test_metricas_nif_adjudicatario_texto.py`:

```python
"""Ataduras de texto de `migraciones/0025_metricas_nif_adjudicatario.sql`
(unidad P7b, criterios P7b-C3..C5 del diseño
`2026-09-24-unidad-p7b-nif-adjudicatario-design.md`).

`0025` re-crea dos vistas de `0019` y sólo cambia una cosa: el NIF del
adjudicatario se lee como `upper(nif_adjudicatario)`, la identidad que ya
usan la ficha (DF1-4) y `buscar_adjudicatarios` (`0024`). Se ata lo que se
promete:

- **`0025` es la última que define cada una de las dos vistas**, y sólo
  lleva dos `CREATE OR REPLACE VIEW`;
- **deshacer el `upper()` da el cuerpo de `0019` carácter por carácter**:
  ninguna otra columna, filtro ni espacio se ha movido;
- **las guardas de P7 valen también aquí**: ningún predicado de cobertura y
  `libro` primero en toda rama.

Sin base de datos: no lleva `db`.
"""

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0025_metricas_nif_adjudicatario.sql"
ANTERIOR = RAIZ / "migraciones" / "0019_metricas.sql"
VISTAS = ("v_metrica_concentracion_organo", "v_metrica_solapamiento")


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


class TestSoloReCreaLasDos:
    def test_es_la_ultima_que_define_cada_una(self):
        for vista in VISTAS:
            assert ultima_que_define_vista(vista) == MIGRACION, vista

    def test_dos_create_or_replace_view_y_nada_mas(self):
        sql = _sql()
        assert len(re.findall(r"\bCREATE\s+OR\s+REPLACE\s+VIEW\b", sql, re.IGNORECASE)) == 2
        assert len(re.findall(r"\bCREATE\b", sql, re.IGNORECASE)) == 2
        for palabra in ("TABLE", "FUNCTION", "INSERT", "UPDATE", "DELETE", "DROP",
                        "ALTER", "TRUNCATE"):
            assert not re.search(rf"\b{palabra}\b", sql, re.IGNORECASE), palabra


class TestSoloCambiaElUpper:
    def test_deshacer_el_upper_da_el_cuerpo_de_0019(self):
        nuevo = MIGRACION.read_text(encoding="utf-8")
        viejo = ANTERIOR.read_text(encoding="utf-8")
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(nuevo, vista)
            assert "upper(nif_adjudicatario)" in cuerpo, vista
            assert cuerpo.replace("upper(nif_adjudicatario)", "nif_adjudicatario") == (
                cuerpo_de_vista(viejo, vista)
            ), vista

    def test_ningun_nif_adjudicatario_queda_sin_upper(self):
        # Mutación: quitar un solo `upper()` -> un `nif_adjudicatario`
        # desnudo nombra al adjudicatario. `adjudicatario_sin_clave` no
        # cuenta: es otra columna.
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(MIGRACION.read_text(encoding="utf-8"), vista)
            desnudos = re.findall(r"(?<!upper\()\bnif_adjudicatario\b", cuerpo)
            assert desnudos == [], vista


class TestLasGuardasDeP7:
    def test_ningun_predicado_de_cobertura(self):
        sql = _sql()
        for nombre, patron in PROHIBIDOS.items():
            assert re.search(patron, sql, flags=re.IGNORECASE) is None, nombre

    def test_libro_primero_en_toda_rama(self):
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(MIGRACION.read_text(encoding="utf-8"), vista)
            assert re.match(
                r"\s*AS\s+SELECT\s+'contratos'(::text)?\s+AS\s+libro\s*,",
                cuerpo, flags=re.IGNORECASE,
            ), vista
```

Check what `cuerpo_de_vista` returns: text starting right after the view's name, e.g. ` AS\nSELECT ...`. If `test_libro_primero_en_toda_rama`'s regex does not match that shape, adjust the regex to the real shape. Show the adjustment matches `0019`'s bodies too, without weakening it.

- [ ] **Step 3: Run the new tests and see them fail**

Run: `uv run pytest tests/db/test_metricas.py -k "minusculas" tests/db/test_metricas_nif_adjudicatario_texto.py -q`
Expected: the two behaviour tests FAIL (three adjudicatarios / no row for the lowercase NIF), and the text tests FAIL (`FileNotFoundError` for `0025`).

- [ ] **Step 4: Write the migration**

Create `migraciones/0025_metricas_nif_adjudicatario.sql`. It starts with a Spanish header comment in the style of `0023`'s. The header covers:
- (a) the defect, measured: two views read `nif_adjudicatario` as stored while F1 (DF1-4), `0024` and `entidad.nif` use uppercase; 0 lowercase rows on 5433 and in the fixture on 2026-09-24, so the defect is latent;
- (b) why the view and not the parser (a data change with a reprocessing cost);
- (c) why `CREATE OR REPLACE VIEW` is enough: same columns and types.

Then, for each of the two views, copy `0019`'s statement **verbatim** from `CREATE VIEW` to its `;`:
- change `CREATE VIEW` to `CREATE OR REPLACE VIEW`;
- replace every `nif_adjudicatario` that names the awardee with `upper(nif_adjudicatario)`, without re-aligning any padding. That is one occurrence in `v_metrica_concentracion_organo` (inside the `CASE`) and two in `v_metrica_solapamiento` (the `SELECT` and the `GROUP BY`). `adjudicatario_sin_clave` is a different column; leave it alone.

Do not write the bodies from memory: copy them out of `migraciones/0019_metricas.sql` (lines ~216-238 and ~240-259).

- [ ] **Step 5: Run and see them pass**

Run: `uv run pytest tests/db/test_metricas.py tests/db/test_metricas_esquema.py tests/db/test_metricas_texto.py tests/db/test_metricas_nif_adjudicatario_texto.py tests/comandos/test_metricas.py tests/bdd/test_metricas.py -q`
Expected: all PASS, the pre-existing P7 tests included and unchanged.

- [ ] **Step 6: Mutation checks**

| mutation (in `0025`) | test that must fail |
|---|---|
| C1: `upper(nif_adjudicatario)` → `nif_adjudicatario` in the concentration view | `test_un_nif_en_minusculas_es_el_mismo_adjudicatario`, `test_ningun_nif_adjudicatario_queda_sin_upper` |
| C2a: remove `upper()` from the solapamiento `SELECT` only | `test_un_nif_en_minusculas_en_el_boe_se_encuentra_con_su_entidad` (a Postgres error on the `GROUP BY` also counts as red; record which) |
| C2b: remove `upper()` from the solapamiento `GROUP BY` only | same as C2a |
| C3: append `CREATE TABLE p7b_x (a int);` | `test_dos_create_or_replace_view_y_nada_mas` |
| C4: change `sum(importe_adjudicacion)` to `sum(importe_adjudicacion) + 0` in one body | `test_deshacer_el_upper_da_el_cuerpo_de_0019` |
| C5: add `WHERE nif_adjudicatario IS NOT NULL AND 'v_cobertura' <> ''` in a body | `test_ningun_predicado_de_cobertura` |

Restore after each with `cp` from the `$TMPDIR` copy, then `cmp`.

- [ ] **Step 7: Full suite, then commit**

Run: `uv run pytest -q 2>&1 | tail -3`. The previous figure on `main` is 2833 passed, 11 deselected, 1 xfailed; it should now be 2833 plus the new tests. Then:

```bash
git add migraciones/0025_metricas_nif_adjudicatario.sql tests/db/test_metricas.py tests/db/test_metricas_nif_adjudicatario_texto.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P7b, tarea 1: \`0025\` re-crea \`v_metrica_concentracion_organo\` y \`v_metrica_solapamiento\` con \`upper(nif_adjudicatario)\`, la identidad del adjudicatario que ya usan la ficha y \`buscar_adjudicatarios\`: un NIF en minúsculas deja de contar como otro adjudicatario y de desaparecer del solapamiento

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Documentation

**Files:** `PROGRESS.md` (§33 above §32, header state line, suite line), `AGENTS.md` (line 13's migration state), `docs/superpowers/specs/estado-actual.md` (Built row + an unapplied-`0025` paragraph next to `0024`'s), `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md` (a dated note under §P7), `docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md` (a dated note where it describes the two views).

- [ ] **Step 1: Read-only check on 5433.** Use a `read_only` psycopg connection to `postgresql://boe:boe@localhost:5433/boe` and run only these two statements:
  - `SELECT count(*) FROM migracion` (expect 22);
  - `SELECT count(*) FROM contrato WHERE valid_to IS NULL AND nif_adjudicatario <> upper(nif_adjudicatario)` (expect 0).
  Quote both outputs.
- [ ] **Step 2: `PROGRESS.md` §33** goes above `## 32. Unit P3b`. Title: `## 33. Unit P7b — "One awardee identity in the metric views". Built 2026-09-24`. It links the design and the plan, lists commits (`git log --format='| \`%h\` | %s |' --reverse main..HEAD`), and says:
  - it was found, not requested;
  - `0025` is written and unapplied on 5433 (with `0023`, `0024`);
  - no figure served today changes (0 lowercase rows, quoting Step 1);
  - the test suite line.
  Append to the header's `State:` paragraph: `*(2026-09-24: **unit P7b built** — the two metric views that read a BOE awardee's NIF (`v_metrica_concentracion_organo`, `v_metrica_solapamiento`) now read `upper(nif_adjudicatario)`, the identity F1 and P3b already use; latent, 0 lowercase NIFs today; migration `0025` **written, unapplied on 5433**. §33.)*`. Update the `Test suite:` line's leading figure, keeping its history.
- [ ] **Step 3: The other documents.**
  - `AGENTS.md`: `0023` and `0024` → `0023`, `0024` and `0025` (P7b, awardee NIF in two metric views).
  - `estado-actual.md`: add a row `| P7b | one awardee identity in the metric views | migration `0025`: `v_metrica_concentracion_organo` and `v_metrica_solapamiento` read `upper(nif_adjudicatario)` |`, and a paragraph after `0024`'s saying `0025` is written and unapplied, adds no row, and that the next writing command freezes `0023`–`0025`.
  - `IMPLEMENTATION-ORDER.md` §P7: `> *2026-09-24, unit P7b ([design](../2026-09-24-unidad-p7b-nif-adjudicatario-design.md)): the awardee identity in the two BOE metric views is `upper(nif_adjudicatario)`, as in F1 and P3b; `0025`.*`.
  - The P7 design: a dated one-line note pointing to P7b.
- [ ] **Step 4:** Run `uv run pytest -q 2>&1 | tail -3`; the figure must match §33. Commit the docs with the same identity and trailer, subject `P7b, tarea 2: documentación …`.
