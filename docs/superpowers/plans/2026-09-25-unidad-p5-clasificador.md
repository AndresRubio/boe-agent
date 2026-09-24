# Unit P5 — the award-route classifier, scored once — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A regex classifier that reads a BDNS call's title and returns one of four award-route classes, scored once against a January 2025 held-out set labelled before the regex existed.

**Architecture:**
- A new held-out CSV is drawn with the P4 draw script (plus an exclusion and a new seed) and labelled by the controller.
- `dominio/clasificador_ruta.py` holds `clasificar` (ordered patterns, first match wins) and `evaluar` (confusion matrix, precision and recall as pairs, per stratum).
- `comandos/evaluar_ruta.py`, a read-only entry point with no database, prints the held-out block and then the development block.
- The held-out matrix of `regex-v1` is pinned by a test.

**Tech Stack:** Python 3.12, standard library only in `dominio/`, pytest, and `uv run`. Postgres 5433 is used **read-only** once, for the draw.

**Spec:** [`docs/superpowers/specs/2026-09-24-unidad-p5-clasificador-design.md`](../specs/2026-09-24-unidad-p5-clasificador-design.md). The labelling guide: [`docs/superpowers/specs/2026-09-24-p4-guia-de-etiquetado.md`](../specs/2026-09-24-p4-guia-de-etiquetado.md).

## Global Constraints

- **Workspace.** Work in the worktree `/Users/autobot/Desktop/projects/boe-agent/.claude/worktrees/p5`, on branch `p5-clasificador`. Run `uv sync --all-extras` once there. Run tests with `uv run pytest -q <paths>`.
- **Commits.** Author with `git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit`. Write messages in Spanish, like the repo's history. Every message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. No `--no-verify`. No push.
- **No live requests.** Nothing touches BDNS or BOE. The only database contact in the whole plan is Task 1's draw: a `SELECT` on 5433 whose transaction is always rolled back.
- **The held-out file.** Implementers and reviewers of Tasks 3, 4 and 5 must never open `src/boe_agent/datos/ruta_concesion_prueba.csv`, or print, read or inspect its rows by any means (a DP5-4 requirement). The only code of theirs that may touch it is the membership guard in Task 3, which asserts `clase in CLASES` and prints nothing.
- **Names and values.** These are exact and are copied verbatim:
  - classes: `CLASES` (from `boe_agent.dominio.ruta_concesion`), never redefined;
  - `METODO = "regex"` and `VERSION = "regex-v1"`;
  - the seed: `SEMILLA_PRUEBA = "p5-prueba-2026-09-24"`;
  - the quotas: `CUOTAS_PRUEBA = {"ESTADO": 54, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 0}`;
  - `etiquetador = "claude-opus-5-5"`;
  - `nota = "R<n> · <alta|media|baja> · <motivo>"`.
- **Figures are pairs.** Every figure is printed as a pair: `n/d = x.x%`. A zero denominator prints `0/0 = sin filas`. A bare percentage is never printed.
- **Library boundaries.** `dominio/` imports the standard library and `boe_agent.dominio.*` only. `comandos/evaluar_ruta.py` imports nothing from `boe_agent.db`.
- **House style.** Identifiers, docstrings and messages are in Spanish. Docstrings carry a `Por qué:` paragraph where the reason isn't obvious, as the neighbouring modules do.
- **Suite baseline.** `main` at the start of this plan: **2,843 passed, 11 deselected, 1 xfailed**.

---

### Task 1: The held-out draw, its loader, and the unlabelled file

**Files:**
- Modify: `tests/fixtures/muestrear_ruta_concesion.py`: add `excluir` to `muestrear`, the P5 constants, and a `--prueba` mode in `main`.
- Modify: `tests/db/test_muestrear_ruta_concesion.py`: two DB tests.
- Modify: `src/boe_agent/dominio/ruta_concesion.py`: `cargar_prueba`, and error messages that name the right file.
- Modify: `tests/dominio/test_ruta_concesion.py`: loader tests.
- Create: `src/boe_agent/datos/ruta_concesion_prueba.csv`, produced by the draw and never hand-edited.
- Modify: `tests/fixtures/test_poblaciones.py`: quota, disjointness and honorific tests for the packaged held-out file.

**Interfaces:**
- Produces:
  - `muestrear(conn, *, semilla=SEMILLA, cuotas=CUOTAS, excluir: tuple[int, ...] = ()) -> list[tuple[int, str, str]]`;
  - `SEMILLA_PRUEBA`, `CUOTAS_PRUEBA` and `RUTA_PRUEBA` in the draw script;
  - `ruta_concesion.cargar_prueba(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]`, the same validation as `cargar_etiquetas` over `ruta_concesion_prueba.csv`.

- [ ] **Step 1: Write the failing DB tests** (append to `tests/db/test_muestrear_ruta_concesion.py`)

```python
def test_excluir_saca_esos_ids_y_la_cuota_se_llena_con_otros(sembrada):
    primero = muestrear(sembrada)
    fuera = tuple(f[0] for f in primero if f[1] == "ESTADO")[:10]
    filas = muestrear(sembrada, excluir=fuera)
    assert not {f[0] for f in filas} & set(fuera)
    # ESTADO tiene 70: sin esos 10 quedan 60, justo la cuota.
    assert sum(1 for f in filas if f[1] == "ESTADO") == 60


def test_una_cuota_cero_no_devuelve_filas_de_ese_estrato(sembrada):
    cuotas = {"ESTADO": 5, "AUTONOMICA": 5, "LOCAL": 5, "OTROS": 0}
    filas = muestrear(sembrada, cuotas=cuotas)
    assert sum(1 for f in filas if f[1] == "OTROS") == 0
    assert len(filas) == 15
```

- [ ] **Step 2: Run them and check they fail**

Run: `uv run pytest -q tests/db/test_muestrear_ruta_concesion.py -k "excluir or cuota_cero"`
Expected: FAIL. The first test fails with `TypeError: muestrear() got an unexpected keyword argument 'excluir'`. The second may already pass: keep it, because it pins the behaviour.

- [ ] **Step 3: Implement `excluir` and the P5 constants** in `tests/fixtures/muestrear_ruta_concesion.py`

Change the CTE's `WHERE` and the signature. The default `excluir=()` leaves the P4 draw unchanged.

```python
SEMILLA_PRUEBA = "p5-prueba-2026-09-24"
#: P5 (DP5-1): todo ESTADO que queda en enero tras las 200 de desarrollo (54),
#: 60 AUTONOMICA, 60 LOCAL; OTROS no tiene ninguna libre.
CUOTAS_PRUEBA = {"ESTADO": 54, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 0}
RUTA_PRUEBA = RAIZ / "src" / "boe_agent" / "datos" / "ruta_concesion_prueba.csv"
```

In `_CONSULTA`, replace
`    WHERE valid_to IS NULL AND nivel1 = ANY(%(estratos)s)`
with
`    WHERE valid_to IS NULL AND nivel1 = ANY(%(estratos)s)
      AND NOT (id_convocatoria = ANY(%(excluir)s::bigint[]))`

```python
def muestrear(
    conn, *, semilla: str = SEMILLA, cuotas: dict[str, int] = CUOTAS,
    excluir: tuple[int, ...] = (),
) -> list[tuple[int, str, str]]:
    # docstring: add one line — "`excluir`: ids que no pueden salir (P5: las
    # 200 de desarrollo). Vacío por defecto: el sorteo de P4 no cambia."
    estratos = list(cuotas)
    with conn.cursor() as cur:
        cur.execute(
            _CONSULTA,
            {"estratos": estratos, "semilla": semilla, "cuotas": json.dumps(cuotas),
             "excluir": list(excluir)},
        )
        return [tuple(f) for f in cur.fetchall()]
```

In `main`, add the `--prueba` mode:

```python
def main(argv: list[str]) -> int:
    from boe_agent.db.conexion import conectar
    from boe_agent.dominio.ruta_concesion import cargar_etiquetas

    argumentos = [a for a in argv[1:] if a != "--prueba"]
    prueba = "--prueba" in argv[1:]
    semilla, cuotas = (SEMILLA_PRUEBA, CUOTAS_PRUEBA) if prueba else (SEMILLA, CUOTAS)
    excluir = tuple(e.id_convocatoria for e in cargar_etiquetas()) if prueba else ()
    ruta = Path(argumentos[0]) if argumentos else (RUTA_PRUEBA if prueba else RUTA_POR_DEFECTO)
    conn = conectar()
    try:
        filas = muestrear(conn, semilla=semilla, cuotas=cuotas, excluir=excluir)
    finally:
        conn.rollback()
        conn.close()
    escribir_csv(filas, ruta)
    for estrato in cuotas:
        print(f"{estrato}: {sum(1 for f in filas if f[1] == estrato)}")
    print(f"total: {len(filas)} -> {ruta}")
    for fila in senalar_honorificos(filas):
        print(f"honorífico: {fila[0]} {fila[2]}", file=sys.stderr)
    return 0
```

Update the module docstring's usage block with the second form:
`BOE_AGENT_DSN=... uv run python tests/fixtures/muestrear_ruta_concesion.py --prueba [ruta.csv]`, and add one sentence saying it draws P5's held-out set, excluding the development ids.

- [ ] **Step 4: Run the DB tests**

Run: `uv run pytest -q tests/db/test_muestrear_ruta_concesion.py`
Expected: all PASS (they need Docker, like every `db` test).

- [ ] **Step 5: Write the failing loader tests** (in `tests/dominio/test_ruta_concesion.py`, add `cargar_prueba` to the import list)

```python
class TestCargarPrueba:
    def test_valida_igual_que_el_de_desarrollo(self, tmp_path):
        ruta = _csv(tmp_path, ["1,ESTADO,Ayudas 1,convenio,owner,2026-09-24,"])
        assert cargar_prueba(ruta=ruta)[0].ruta_concesion == "convenio"

    def test_el_error_nombra_el_fichero_de_prueba(self, tmp_path, monkeypatch):
        from boe_agent.dominio import ruta_concesion as rc

        monkeypatch.setattr(rc, "_leer", lambda ruta, nombre: "id_convocatoria,nivel1,convocatoria,ruta_concesion,etiquetador,fecha_etiqueta,nota\nx,ESTADO,A,,,,\n")
        rc.cargar_prueba.cache_clear()
        with pytest.raises(ValueError, match="ruta_concesion_prueba.csv"):
            rc.cargar_prueba()
        rc.cargar_prueba.cache_clear()

    def test_el_de_desarrollo_sigue_nombrando_el_suyo(self, tmp_path):
        ruta = _csv(tmp_path, ["x,ESTADO,A,,,,"])
        with pytest.raises(ValueError, match="ruta_concesion_etiquetas.csv"):
            cargar_etiquetas(ruta=ruta)
```

- [ ] **Step 6: Run them and check they fail**

Run: `uv run pytest -q tests/dominio/test_ruta_concesion.py -k Prueba`
Expected: FAIL with `ImportError: cannot import name 'cargar_prueba'`.

- [ ] **Step 7: Implement `cargar_prueba`** in `src/boe_agent/dominio/ruta_concesion.py`

- Add `_NOMBRE_PRUEBA = "ruta_concesion_prueba.csv"`.
- Change `_leer(ruta)` to `_leer(ruta, nombre)` (`joinpath(nombre)`).
- Move the body of `cargar_etiquetas` into `def _cargar(nombre: str, ruta: Path | None) -> tuple[Etiqueta, ...]`. Every message that says `{_NOMBRE_CSV}` now says `{nombre}`, and `_leer(ruta, nombre)` is called.

Then:

```python
@functools.cache
def cargar_etiquetas(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]:
    # (keep the existing docstring unchanged)
    return _cargar(_NOMBRE_CSV, ruta)


@functools.cache
def cargar_prueba(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]:
    """Las filas del conjunto de prueba de P5 (`ruta_concesion_prueba.csv`),
    con la misma validación que `cargar_etiquetas`.

    Por qué: P5 mide la regex una sola vez sobre convocatorias que nadie vio al
    escribirla (DP5-1, DP5-5); el fichero es otro, la regla de validez es la misma."""
    return _cargar(_NOMBRE_PRUEBA, ruta)
```

- [ ] **Step 8: Run the loader tests**

Run: `uv run pytest -q tests/dominio/test_ruta_concesion.py`
Expected: all PASS.

- [ ] **Step 9: Draw the held-out set twice on 5433 (read-only) and compare**

```bash
S=/private/tmp/claude-501/-Users-autobot-Desktop-projects-boe-agent/3a534ef0-b7f3-475d-9ee8-135feade7732/scratchpad/p5
mkdir -p $S
BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe uv run python tests/fixtures/muestrear_ruta_concesion.py --prueba $S/a.csv
BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe uv run python tests/fixtures/muestrear_ruta_concesion.py --prueba $S/b.csv
cmp $S/a.csv $S/b.csv && cp $S/a.csv src/boe_agent/datos/ruta_concesion_prueba.csv
```

Expected: `ESTADO: 54`, `AUTONOMICA: 60`, `LOCAL: 60`, `OTROS: 0` and `total: 174`, with `cmp` silent. **Record every `honorífico:` line printed on stderr in the report.** The controller reviews each one before Step 10. If `migracion` holds anything but 25 rows, stop and report; the draw applies nothing.

- [ ] **Step 10: Write the packaged-file tests** (in `tests/fixtures/test_poblaciones.py`, after the P4 tests)

`HONORIFICOS_REVISADOS_PRUEBA` is the set of ids from Step 9's `honorífico:` lines, **as reviewed and approved by the controller**. It is `set()` if none were flagged. The comment above it says, per id, why that title names no natural-person recipient.

```python
RUTA_PRUEBA = FIXTURES.parents[1] / "src" / "boe_agent" / "datos" / "ruta_concesion_prueba.csv"

#: Títulos del conjunto de prueba que el patrón de honorífico marca, revisados el
#: 2026-09-25 (P5, tarea 1): <one line per id, or "ninguno">.
HONORIFICOS_REVISADOS_PRUEBA: set[int] = set()


def test_la_prueba_p5_tiene_las_cuotas_del_diseno():
    from boe_agent.dominio.ruta_concesion import balance, cargar_prueba

    etiquetas = cargar_prueba(ruta=RUTA_PRUEBA)
    assert len(etiquetas) == 174
    assert {n: p.denominador for n, p in balance(etiquetas).items()} == {
        "ESTADO": 54, "AUTONOMICA": 60, "LOCAL": 60, "OTROS": 0
    }


def test_la_prueba_p5_no_comparte_ninguna_convocatoria_con_desarrollo():
    from boe_agent.dominio.ruta_concesion import cargar_etiquetas, cargar_prueba

    desarrollo = {e.id_convocatoria for e in cargar_etiquetas(ruta=RUTA_ETIQUETAS)}
    prueba = {e.id_convocatoria for e in cargar_prueba(ruta=RUTA_PRUEBA)}
    assert len(desarrollo) == 200 and len(prueba) == 174
    assert not desarrollo & prueba


def test_ningun_titulo_de_la_prueba_p5_nombra_a_una_persona_sin_revisar():
    from boe_agent.dominio.ruta_concesion import cargar_prueba
    from tests.fixtures.muestrear_ruta_concesion import senalar_honorificos

    filas = [(e.id_convocatoria, e.nivel1, e.convocatoria) for e in cargar_prueba(ruta=RUTA_PRUEBA)]
    marcados = {f[0] for f in senalar_honorificos(filas)}
    assert marcados == HONORIFICOS_REVISADOS_PRUEBA, marcados ^ HONORIFICOS_REVISADOS_PRUEBA
```

Also add to `tests/dominio/test_ruta_concesion.py`, in `TestElFicheroEmpaquetado`:

```python
    def test_la_prueba_empaquetada_existe_y_aun_no_esta_etiquetada(self):
        from boe_agent.dominio.ruta_concesion import cargar_prueba

        etiquetas = cargar_prueba()
        assert len(etiquetas) == 174
        assert all(e.ruta_concesion is None for e in etiquetas)
```

Task 2 replaces this last test once the file is labelled.

- [ ] **Step 11: Run the touched tests**

Run: `uv run pytest -q tests/fixtures/test_poblaciones.py tests/dominio/test_ruta_concesion.py tests/db/test_muestrear_ruta_concesion.py`
Expected: all PASS.

- [ ] **Step 12: Commit**

```bash
git add tests/fixtures/muestrear_ruta_concesion.py tests/db/test_muestrear_ruta_concesion.py src/boe_agent/dominio/ruta_concesion.py tests/dominio/test_ruta_concesion.py src/boe_agent/datos/ruta_concesion_prueba.csv tests/fixtures/test_poblaciones.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P5, tarea 1: el conjunto de prueba sorteado (semilla p5-prueba-2026-09-24, 54/60/60/0, sin ninguna de las 200 de desarrollo; dos sorteos en 5433 idénticos byte a byte), cargar_prueba con la misma validación, y el fichero sin etiquetar

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Label the held-out set (the controller, not a subagent)

The controller does this task itself, using the P4 protocol (guide §4). No regex exists yet. The commit made here must come before any commit that creates `src/boe_agent/dominio/clasificador_ruta.py` (spec C2).

**Files:**
- Modify: `src/boe_agent/datos/ruta_concesion_prueba.csv`. Only the four label columns change; the three drawn columns stay byte-identical.
- Create: `docs/superpowers/specs/2026-09-25-p5-prueba-segunda-lectura.csv`, the blind second reading.
- Modify: `tests/dominio/test_ruta_concesion.py`. The rule-consistency and labeller tests run over both files.
- Modify: `tests/fixtures/test_poblaciones.py`. The held-out quotas become labelled counts.

**Interfaces:**
- Produces: `cargar_prueba()` returns 174 labelled rows, 54/60/60/0, so `conjunto_evaluable(cargar_prueba())` returns 174 rows (OTROS is exempt with `0/0`).

- [ ] **Step 1: First pass.** Label each of the 174 titles with the guide's rules R1–R8, writing a rule, a confidence and a reason to `$S/primera_prueba.csv` (`id_convocatoria,regla,confianza,motivo`).

- [ ] **Step 2: Blind second pass.** Dispatch an **Opus** subagent, the same brief as P4's second reading. It may read only the guide and a copy of the unlabelled held-out CSV, and it writes `$S/segunda_prueba.csv`. It must not see the first pass.

- [ ] **Step 3: Compare and settle.** Compute class agreement, rule agreement and Cohen's κ, with the script used for P4 (`comparar.py`) pointed at the two P5 files. Settle each class disagreement by guide §4: a genuine ambiguity stays `sin_determinar` or takes the lower confidence, and the `nota` records the other reading.

- [ ] **Step 4: Write the labels into the CSV.** Use Python's `csv` module, as in P4, filling:
  - `ruta_concesion`, the class of the rule;
  - `etiquetador=claude-opus-5-5`;
  - `fecha_etiqueta`, today's ISO date;
  - `nota=R<n> · <confianza> · <motivo>`.

  Assert that the drawn columns are unchanged, byte for byte, on all 174 lines.

- [ ] **Step 5: Update the tests.** In `tests/dominio/test_ruta_concesion.py`:
  - replace `test_la_prueba_empaquetada_existe_y_aun_no_esta_etiquetada` with the version below;
  - parametrize the two existing tests `test_el_etiquetador_dice_que_es_un_modelo` and `test_cada_etiqueta_es_la_de_la_regla_que_cita_su_nota` over both loaders.

```python
    def test_la_prueba_empaquetada_esta_etiquetada_y_es_evaluable(self):
        from boe_agent.dominio.ruta_concesion import cargar_prueba

        etiquetas = cargar_prueba()
        assert len(etiquetas) == 174
        assert all(e.ruta_concesion is not None for e in etiquetas)
        assert [(p.numerador, p.denominador) for p in balance(etiquetas).values()] == [
            (54, 54), (60, 60), (60, 60), (0, 0)
        ]
        assert len(conjunto_evaluable(etiquetas)) == 174
```

The parametrization, applied to both existing tests: `@pytest.mark.parametrize("cargar", [cargar_etiquetas, cargar_prueba], ids=["desarrollo", "prueba"])`. Each body calls `cargar()` instead of `cargar_etiquetas()`.

- [ ] **Step 6: Run** `uv run pytest -q tests/dominio/test_ruta_concesion.py tests/fixtures/test_poblaciones.py`. Expected: all PASS. Then change one held-out label by hand without changing its rule and confirm the rule test goes red. Restore the file and confirm it is green again.

- [ ] **Step 7: Commit** the CSV, the second-reading file and both test files. The message names the agreement figure and the number of disagreements.

---

### Task 3: `clasificar`: the regex (written by a subagent that never reads the held-out file)

**Files:**
- Create: `src/boe_agent/dominio/clasificador_ruta.py`
- Create: `tests/dominio/test_clasificador_ruta.py`

**Interfaces:**
- Consumes: `boe_agent.dominio.ruta_concesion.CLASES`, `cargar_etiquetas`, `cargar_prueba` (membership guard only).
- Produces:

```python
METODO: str = "regex"
VERSION: str = "regex-v1"

@dataclass(frozen=True)
class Clasificacion:
    clase: str   # always in CLASES
    regla: str   # name of the pattern that decided, or "ninguna"

def normalizar(titulo: str) -> str: ...
def clasificar(titulo: str) -> Clasificacion: ...
```

**Why this task has no pattern code in the plan.** DP5-4 requires the regex to be written by someone who has never seen the held-out titles. The controller has seen them (Task 2), so it cannot write the patterns into this plan. The implementer writes them from:
- the labelling guide (its §1 rules, §3 traps);
- the development CSV `src/boe_agent/datos/ruta_concesion_etiquetas.csv`, whose `nota` column cites the rule behind every label.

The implementer may measure its own accuracy on the development CSV with a scratch script. **It must not open the held-out file.**

- [ ] **Step 1: Write the failing tests** in `tests/dominio/test_clasificador_ruta.py`. The titles are invented, and none is copied from the held-out set.

```python
"""Tests de `boe_agent.dominio.clasificador_ruta.clasificar` (P5): títulos
inventados, una prueba por regla de la guía de P4 y las trampas conocidas.
Puros: sin red, sin base."""

from __future__ import annotations

import pytest

from boe_agent.dominio.clasificador_ruta import METODO, VERSION, Clasificacion, clasificar, normalizar
from boe_agent.dominio.ruta_concesion import CLASES, cargar_etiquetas, cargar_prueba

CASOS = [
    # R1: convenio
    ("Convenio de colaboración entre el Ayuntamiento de Villanueva y la Asociación Cultural El Olivo 2025", "convenio"),
    ("Conveni de col·laboració amb l'Associació de Veïns del Carme", "convenio"),
    # R1+D: convenio aunque diga nominativa (decisión del dueño, P4)
    ("CONVENIO DE SUBVENCIÓN NOMINATIVA AL CLUB ATLETISMO RIBERA 2025", "convenio"),
    # R2: directa explícita
    ("Subvención nominativa a la Asociación de Vecinos San Roque para 2025", "concesion_directa"),
    ("Concesión directa de una subvención a la Federación Provincial de Bandas de Música", "concesion_directa"),
    ("Subvencions previstes nominativament en el pressupost municipal 2025", "concesion_directa"),
    ("Subvención excepcional a la Fundación Hospital de la Villa", "concesion_directa"),
    # R3: competitiva explícita
    ("Convocatoria de subvenciones en régimen de concurrencia competitiva para asociaciones juveniles 2025", "concurrencia_competitiva"),
    ("Concurso de escaparates navideños 2024", "concurrencia_competitiva"),
    ("Premios a la innovación educativa 2025", "concurrencia_competitiva"),
    # R4: abierta no competitiva y pagos de la PAC -> concurrencia_competitiva
    ("Subvenciones en régimen de concurrencia no competitiva para la digitalización de comercios", "concurrencia_competitiva"),
    ("Pagos directos a la agricultura y la ganadería, campaña 2025", "concurrencia_competitiva"),
    # R5: asignaciones a grupos políticos
    ("Asignación económica al grupo político municipal Vecinos por Alameda, enero 2025", "concesion_directa"),
    # R6: un destinatario nombrado, en singular
    ("Subvención a la Asociación Protectora de Animales La Huella", "concesion_directa"),
    # R7: convocatoria abierta
    ("Resolución por la que se convocan ayudas para la contratación de personas desempleadas", "concurrencia_competitiva"),
    ("Bases reguladoras de las ayudas a la rehabilitación de fachadas en el casco histórico", "concurrencia_competitiva"),
    # R8 y trampas: sin determinar
    ("Línea Directa de Innovación del CDTI para medianas empresas", "sin_determinar"),
    ("Línea ICO Empresas y Emprendedores 2025", "sin_determinar"),
    ("Ayudas para la mejora de explotaciones ganaderas", "sin_determinar"),
    ("Subvenciones a asociaciones culturales del municipio", "sin_determinar"),
]


@pytest.mark.parametrize("titulo,clase", CASOS, ids=[c[0][:40] for c in CASOS])
def test_cada_regla_de_la_guia(titulo, clase):
    assert clasificar(titulo).clase == clase


def test_la_linea_directa_de_innovacion_no_es_concesion_directa():
    assert clasificar("LÍNEA DIRECTA DE INNOVACIÓN").clase != "concesion_directa"


def test_las_ayudas_directas_de_la_pac_no_son_concesion_directa():
    titulo = "Ayudas directas a la agricultura y la ganadería y otros regímenes de ayuda, campaña 2025"
    assert clasificar(titulo).clase != "concesion_directa"


def test_convenio_gana_a_nominativa_en_cualquier_orden():
    assert clasificar("Subvención nominativa en el marco del convenio con la Fundación Mar").clase == "convenio"


def test_mayusculas_acentos_y_espacios_no_cambian_la_clase():
    a = clasificar("CONCESIÓN   DIRECTA de subvención a la Cofradía del Carmen")
    b = clasificar("concesion directa de subvencion a la cofradia del carmen")
    assert a == b and a.clase == "concesion_directa"


def test_normalizar():
    assert normalizar("  CONCESIÓN\tDirecta  ") == "concesion directa"


def test_sin_patron_es_sin_determinar_con_regla_ninguna():
    assert clasificar("Xyzzy 2025") == Clasificacion("sin_determinar", "ninguna")


def test_constantes():
    assert (METODO, VERSION) == ("regex", "regex-v1")


def test_la_clasificacion_es_inmutable():
    c = clasificar("Premios de pintura 2025")
    with pytest.raises(Exception):
        c.clase = "convenio"


@pytest.mark.parametrize("cargar", [cargar_etiquetas, cargar_prueba], ids=["desarrollo", "prueba"])
def test_toda_clase_devuelta_esta_en_clases(cargar):
    # Guarda del diseño §4. Sólo afirma pertenencia: no imprime ni cuenta nada
    # del conjunto de prueba (DP5-4, DP5-5).
    assert all(clasificar(e.convocatoria).clase in CLASES for e in cargar())
```

- [ ] **Step 2: Run them and check they fail**

Run: `uv run pytest -q tests/dominio/test_clasificador_ruta.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'boe_agent.dominio.clasificador_ruta'`.

- [ ] **Step 3: Write `src/boe_agent/dominio/clasificador_ruta.py`**. Fixed structure; the patterns are the implementer's:

```python
"""La ruta de concesión desde el título de una convocatoria (P5).

Una regex ordenada: la primera que casa decide; ninguna da `sin_determinar`.
Sólo biblioteca estándar, sin E/S.

Invariantes:
- `clasificar(...).clase` está siempre en `CLASES` (de `ruta_concesion`, sin
  redefinirlo).
- `VERSION` cambia con cualquier cambio de patrón u orden: la medida de
  prueba de `regex-v1` está fijada por un test y no se hereda (DP5-5).

Spec: `docs/superpowers/specs/2026-09-24-unidad-p5-clasificador-design.md`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from boe_agent.dominio.ruta_concesion import CLASES

METODO = "regex"
VERSION = "regex-v1"


@dataclass(frozen=True)
class Clasificacion:
    clase: str
    regla: str


def normalizar(titulo: str) -> str:
    """`casefold`, sin marcas diacríticas (NFKD) y con los espacios
    colapsados. La única normalización de títulos en Python; la de `0018`
    sirve a la búsqueda en SQL y no se comparte."""
    sin_marcas = "".join(
        c for c in unicodedata.normalize("NFKD", titulo) if not unicodedata.combining(c)
    )
    return " ".join(sin_marcas.casefold().split())


#: (regla, patrón sobre el título normalizado, clase), en orden de precedencia
#: de la guía de P4 §1: convenio antes que directa, las trampas antes que la
#: palabra "directa", etc. El nombre de la regla sale en `Clasificacion.regla`.
_REGLAS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    # ... the implementer's ordered patterns ...
)

assert all(clase in CLASES for _, _, clase in _REGLAS)


def clasificar(titulo: str) -> Clasificacion:
    texto = normalizar(titulo)
    for regla, patron, clase in _REGLAS:
        if patron.search(texto):
            return Clasificacion(clase, regla)
    return Clasificacion("sin_determinar", "ninguna")
```

Constraints on the patterns:
- They are written against the normalised text: lower-case, no accents.
- Their order follows guide §1's precedence.
- Plural "subvenciones a …" must not hit the singular one-recipient rule (R6).
- The traps in guide §3 come before any rule that matches the word `directa` / `directas`.
- Keep the patterns readable, with one short comment per rule citing the guide rule it implements.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest -q tests/dominio/test_clasificador_ruta.py`
Expected: all PASS.

- [ ] **Step 5: Check the development accuracy with a scratch script** (not committed). Use only `cargar_etiquetas()`. Report the class agreement on the 200 development rows, overall and per stratum, in the task report. It is optimistic by construction. **Do not run anything on `cargar_prueba()`.**

- [ ] **Step 6: Commit**

```bash
git add src/boe_agent/dominio/clasificador_ruta.py tests/dominio/test_clasificador_ruta.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P5, tarea 3: clasificar, la regex regex-v1 ordenada por la precedencia de la guía de P4 (convenio antes que directa, las trampas de 'directa' antes que la palabra), escrita sin abrir el conjunto de prueba; títulos inventados, una prueba por regla

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: `evaluar`: the score as pairs

**Files:**
- Modify: `src/boe_agent/dominio/clasificador_ruta.py`, appending `Evaluacion` and `evaluar`.
- Modify: `tests/dominio/test_clasificador_ruta.py`, appending the hand-computed test.

**Interfaces:**
- Consumes: `clasificar`; `ruta_concesion.Par`, `Etiqueta`, `CLASES`, `conjunto_evaluable`.
- Produces:

```python
class Evaluacion(NamedTuple):
    estrato: str                               # "ESTADO" | "AUTONOMICA" | "LOCAL" | "OTROS" | "TODOS"
    filas: int
    matriz: dict[tuple[str, str], int]         # (etiquetada, predicha) -> n; all 16 cells present
    precision: dict[str, Par]                  # clase -> Par(aciertos, predichas de la clase)
    exhaustividad: dict[str, Par]              # clase -> Par(aciertos, etiquetadas de la clase)
    directa_etiquetada: Par                    # Par(etiquetadas concesion_directa, filas)
    directa_predicha: Par                      # Par(predichas concesion_directa, filas)

ESTRATOS_EVALUADOS = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS", "TODOS")

def evaluar(etiquetas, clasificar=clasificar) -> tuple[Evaluacion, ...]:
    """In ESTRATOS_EVALUADOS order. Calls `conjunto_evaluable(etiquetas)` first,
    so it raises `ConjuntoSinEtiquetar` below 30 per non-exempt stratum."""
```

`Par.poblacion` strings, exact:
- precision: `f"predichas {clase} en {estrato}"`;
- recall: `f"etiquetadas {clase} en {estrato}"`;
- the two direct-award pairs: `f"convocatorias de {estrato}"`.

- [ ] **Step 1: Write the failing hand-computed test** (append to `tests/dominio/test_clasificador_ruta.py`)

```python
from datetime import date

from boe_agent.dominio.clasificador_ruta import ESTRATOS_EVALUADOS, evaluar
from boe_agent.dominio.ruta_concesion import ConjuntoSinEtiquetar, Etiqueta, Par

D, C, V, S = "concesion_directa", "concurrencia_competitiva", "convenio", "sin_determinar"


def _conjunto():
    """(nivel1, etiquetada, predicha, veces). Hecho a mano:
    ESTADO 30: 8 D→D, 2 D→C, 18 C→C, 2 C→D.
    AUTONOMICA 30: 5 V→V, 20 S→S, 5 S→D.
    LOCAL 30: 30 C→C.  OTROS: ninguna."""
    plan = [
        ("ESTADO", D, D, 8), ("ESTADO", D, C, 2), ("ESTADO", C, C, 18), ("ESTADO", C, D, 2),
        ("AUTONOMICA", V, V, 5), ("AUTONOMICA", S, S, 20), ("AUTONOMICA", S, D, 5),
        ("LOCAL", C, C, 30),
    ]
    etiquetas, predicha = [], {}
    for nivel1, etiquetada, pred, veces in plan:
        for _ in range(veces):
            n = len(etiquetas) + 1
            titulo = f"T{n}"
            etiquetas.append(Etiqueta(n, nivel1, titulo, etiquetada, "x", date(2026, 9, 25), ""))
            predicha[titulo] = pred
    return tuple(etiquetas), (lambda t: Clasificacion(predicha[t], "fija"))


def _por_estrato():
    etiquetas, falsa = _conjunto()
    return {e.estrato: e for e in evaluar(etiquetas, falsa)}


def test_orden_de_estratos():
    etiquetas, falsa = _conjunto()
    assert tuple(e.estrato for e in evaluar(etiquetas, falsa)) == ESTRATOS_EVALUADOS


def test_estado_a_mano():
    e = _por_estrato()["ESTADO"]
    assert e.filas == 30
    assert e.matriz[(D, D)] == 8 and e.matriz[(D, C)] == 2 and e.matriz[(C, C)] == 18 and e.matriz[(C, D)] == 2
    assert sum(e.matriz.values()) == 30 and len(e.matriz) == 16
    assert e.precision[D] == Par(8, 10, "predichas concesion_directa en ESTADO")
    assert e.exhaustividad[D] == Par(8, 10, "etiquetadas concesion_directa en ESTADO")
    assert e.precision[V] == Par(0, 0, "predichas convenio en ESTADO")
    assert e.directa_etiquetada == Par(10, 30, "convocatorias de ESTADO")
    assert e.directa_predicha == Par(10, 30, "convocatorias de ESTADO")


def test_autonomica_distingue_precision_de_exhaustividad():
    e = _por_estrato()["AUTONOMICA"]
    assert e.precision[S] == Par(20, 20, "predichas sin_determinar en AUTONOMICA")
    assert e.exhaustividad[S] == Par(20, 25, "etiquetadas sin_determinar en AUTONOMICA")
    assert e.precision[D] == Par(0, 5, "predichas concesion_directa en AUTONOMICA")
    assert e.exhaustividad[D] == Par(0, 0, "etiquetadas concesion_directa en AUTONOMICA")
    assert e.directa_etiquetada == Par(0, 30, "convocatorias de AUTONOMICA")
    assert e.directa_predicha == Par(5, 30, "convocatorias de AUTONOMICA")


def test_otros_sin_filas_da_pares_sobre_cero():
    e = _por_estrato()["OTROS"]
    assert e.filas == 0 and sum(e.matriz.values()) == 0
    assert e.directa_etiquetada == Par(0, 0, "convocatorias de OTROS")
    assert all(p.denominador == 0 for p in e.precision.values())


def test_todos_suma_los_estratos():
    e = _por_estrato()["TODOS"]
    assert e.filas == 90
    assert e.matriz[(C, C)] == 48 and e.matriz[(S, D)] == 5
    assert e.precision[D] == Par(8, 15, "predichas concesion_directa en TODOS")
    assert e.exhaustividad[C] == Par(48, 50, "etiquetadas concurrencia_competitiva en TODOS")


def test_bajo_el_minimo_lanza():
    # Un estrato con menos de 30 *filas* está exento (DP4-4), así que recortar
    # filas no dispara nada: ESTADO conserva sus 30 filas y pierde 5 etiquetas.
    etiquetas, falsa = _conjunto()
    sin_cinco = tuple(
        e._replace(ruta_concesion=None, etiquetador=None, fecha_etiqueta=None) if i < 5 else e
        for i, e in enumerate(etiquetas)
    )
    with pytest.raises(ConjuntoSinEtiquetar, match="ESTADO 25/30"):
        evaluar(sin_cinco, falsa)
```

Check of the `TODOS` figures:
- predicted D = 8 + 2 (ESTADO) + 5 (AUTONOMICA) = 15, of which 8 are correct;
- labelled C = 20 (ESTADO) + 30 (LOCAL) = 50, of which 48 are predicted C.

- [ ] **Step 2: Run them and check they fail**

Run: `uv run pytest -q tests/dominio/test_clasificador_ruta.py -k "a_mano or orden or distingue or otros or todos or minimo"`
Expected: FAIL with `ImportError: cannot import name 'ESTRATOS_EVALUADOS'`.

- [ ] **Step 3: Implement** (append to `clasificador_ruta.py`; extend the imports with `NamedTuple` from `typing`, and with `Par`, `conjunto_evaluable` from `ruta_concesion`)

```python
ESTRATOS_EVALUADOS = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS", "TODOS")
ORDEN_CLASES = tuple(sorted(CLASES))


class Evaluacion(NamedTuple):
    """La medida de un estrato (o de todos): la matriz etiquetada × predicha y,
    por clase, precisión y exhaustividad como pares; y la cuota directa
    etiquetada frente a la predicha.

    Por qué: pares, nunca tasas sueltas (la regla del reportero de P7); una
    precisión sobre cero predicciones es `0/0`, no 0 %."""

    estrato: str
    filas: int
    matriz: dict[tuple[str, str], int]
    precision: dict[str, Par]
    exhaustividad: dict[str, Par]
    directa_etiquetada: Par
    directa_predicha: Par


def _medir_estrato(estrato: str, pares: list[tuple[str, str]]) -> Evaluacion:
    matriz = {(a, b): 0 for a in ORDEN_CLASES for b in ORDEN_CLASES}
    for etiquetada, predicha in pares:
        matriz[(etiquetada, predicha)] += 1
    precision, exhaustividad = {}, {}
    for clase in ORDEN_CLASES:
        aciertos = matriz[(clase, clase)]
        predichas = sum(matriz[(a, clase)] for a in ORDEN_CLASES)
        etiquetadas = sum(matriz[(clase, b)] for b in ORDEN_CLASES)
        precision[clase] = Par(aciertos, predichas, f"predichas {clase} en {estrato}")
        exhaustividad[clase] = Par(aciertos, etiquetadas, f"etiquetadas {clase} en {estrato}")
    filas = len(pares)
    poblacion = f"convocatorias de {estrato}"
    return Evaluacion(
        estrato, filas, matriz, precision, exhaustividad,
        Par(sum(1 for a, _ in pares if a == "concesion_directa"), filas, poblacion),
        Par(sum(1 for _, b in pares if b == "concesion_directa"), filas, poblacion),
    )


def evaluar(etiquetas, clasificar=clasificar) -> tuple[Evaluacion, ...]:
    """Mide `clasificar` contra las filas etiquetadas de `etiquetas`, por
    estrato en el orden de `ESTRATOS_EVALUADOS` y para todos juntos.

    Lanza `ConjuntoSinEtiquetar` (vía `conjunto_evaluable`) si un estrato no
    exento tiene menos de 30 etiquetas: ninguna precisión sobre cinco filas."""
    evaluables = conjunto_evaluable(etiquetas)
    pares = [(e.nivel1, e.ruta_concesion, clasificar(e.convocatoria).clase) for e in evaluables]
    salida = [
        _medir_estrato(estrato, [(a, b) for n, a, b in pares if n == estrato])
        for estrato in ESTRATOS_EVALUADOS[:-1]
    ]
    salida.append(_medir_estrato("TODOS", [(a, b) for _, a, b in pares]))
    return tuple(salida)
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest -q tests/dominio/test_clasificador_ruta.py`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/boe_agent/dominio/clasificador_ruta.py tests/dominio/test_clasificador_ruta.py
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P5, tarea 4: evaluar — por estrato y para todos, la matriz etiquetada × predicha, precisión y exhaustividad por clase como pares y la cuota directa etiquetada frente a la predicha; un caso hecho a mano que distingue numerador de denominador

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: `comandos/evaluar_ruta.py`, the eighteenth entry point

**Files:**
- Create: `src/boe_agent/comandos/evaluar_ruta.py`
- Create: `tests/comandos/test_evaluar_ruta.py`
- Modify: `tests/apoyo/test_puntos_de_entrada.py`: `NUMEROS` gains `"eighteen": 18`.
- Modify: `AGENTS.md`:
  - `**Seventeen entry points**` becomes `**Eighteen entry points**`, and `comandos.evaluar_ruta` (18) is appended to the list;
  - the "Every command applies pending migrations first, except …" sentence gains `evaluar_ruta`;
  - one usage line in the command block: `uv run python -m boe_agent.comandos.evaluar_ruta   # P5: the award-route regex scored, held-out first (no database)`.

**Interfaces:**
- Consumes: `clasificador_ruta.evaluar`, `ESTRATOS_EVALUADOS`, `METODO`, `VERSION`, `ORDEN_CLASES`; `ruta_concesion.cargar_prueba`, `cargar_etiquetas`, `ConjuntoSinEtiquetar`.
- Produces:
  - `informar(titulo: str, evaluaciones) -> None`;
  - `formatear_par(p: Par) -> str`;
  - `_main() -> None`, which exits 2 on an unusable file.

Tests never run the command on the packaged files: they replace the loaders. This keeps the one scoring run for Task 6 (DP5-5).

- [ ] **Step 1: Write the failing tests** in `tests/comandos/test_evaluar_ruta.py`

```python
"""`comandos/evaluar_ruta.py`: dos bloques (prueba primero), pares y nunca un
porcentaje suelto, ninguna conexión, y salida 2 con un fichero inservible.
Los cargadores se sustituyen: el test no puntúa el conjunto de prueba (DP5-5)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from boe_agent.comandos import evaluar_ruta
from boe_agent.dominio.ruta_concesion import Etiqueta, Par


def _etiquetas(titulo_base: str):
    filas = []
    for nivel1 in ("ESTADO", "AUTONOMICA", "LOCAL"):
        for i in range(30):
            n = len(filas) + 1
            filas.append(Etiqueta(n, nivel1, f"Premios {titulo_base} {n}", "concurrencia_competitiva",
                                  "x", date(2026, 9, 25), ""))
    return tuple(filas)


@pytest.fixture
def sin_base(monkeypatch):
    import psycopg

    def prohibido(*a, **k):
        raise AssertionError("evaluar_ruta no abre conexiones")

    monkeypatch.setattr(psycopg, "connect", prohibido)
    monkeypatch.delenv("BOE_AGENT_DSN", raising=False)
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", lambda: _etiquetas("p"))
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))


def test_dos_bloques_prueba_primero(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    i = salida.index("prueba (medida única de regex-v1): 90 convocatorias")
    j = salida.index("desarrollo (vista al escribir la regex; optimista): 90 convocatorias")
    assert i < j
    assert "clasificador: regex regex-v1" in salida


def test_cada_estrato_y_todos_salen_en_cada_bloque(sin_base, capsys):
    evaluar_ruta._main()
    salida = capsys.readouterr().out
    for estrato in ("ESTADO", "AUTONOMICA", "LOCAL", "TODOS"):
        assert salida.count(f"  {estrato}: ") == 2
    assert salida.count("  OTROS: 0 convocatorias (sin filas)") == 2


def test_ningun_porcentaje_sin_su_par(sin_base, capsys):
    import re

    evaluar_ruta._main()
    for linea in capsys.readouterr().out.splitlines():
        for m in re.finditer(r"(\S+) = (\d+\.\d)%", linea):
            assert re.fullmatch(r"\d+/\d+", m.group(1)), linea


def test_formatear_par():
    assert evaluar_ruta.formatear_par(Par(8, 10, "p")) == "8/10 = 80.0%"
    assert evaluar_ruta.formatear_par(Par(0, 0, "p")) == "0/0 = sin filas"


def test_un_fichero_inservible_sale_con_2(monkeypatch, capsys):
    def roto():
        raise ValueError("id_convocatoria no entero en ruta_concesion_prueba.csv: 'x'")

    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", roto)
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "ruta_concesion_prueba.csv" in capsys.readouterr().err


def test_bajo_el_minimo_sale_con_2(monkeypatch, capsys):
    # ESTADO conserva sus 30 filas y pierde 5 etiquetas (un estrato con menos de
    # 30 filas estaría exento, DP4-4, y no saldría con 2).
    corto = tuple(
        e._replace(ruta_concesion=None, etiquetador=None, fecha_etiqueta=None) if i < 5 else e
        for i, e in enumerate(_etiquetas("p"))
    )
    monkeypatch.setattr(evaluar_ruta, "cargar_prueba", lambda: corto)
    monkeypatch.setattr(evaluar_ruta, "cargar_etiquetas", lambda: _etiquetas("d"))
    with pytest.raises(SystemExit) as salida:
        evaluar_ruta._main()
    assert salida.value.code == 2
    assert "prueba" in capsys.readouterr().err


def test_no_importa_nada_de_db():
    fuente = Path(evaluar_ruta.__file__).read_text(encoding="utf-8")
    assert "boe_agent.db" not in fuente
```

- [ ] **Step 2: Run them and check they fail**

Run: `uv run pytest -q tests/comandos/test_evaluar_ruta.py`
Expected: FAIL with `ImportError: cannot import name 'evaluar_ruta'`.

- [ ] **Step 3: Implement `src/boe_agent/comandos/evaluar_ruta.py`**

```python
"""Punto de entrada de sólo lectura que mide la regex de la ruta de concesión (P5).

Capa `comandos/`: **no abre ninguna conexión**, no aplica ninguna migración y
no sale a la red. Lee los dos ficheros empaquetados de etiquetas e imprime dos
bloques: primero el de prueba (la medida única de `regex-v1`, DP5-5) y después
el de desarrollo (visto al escribir la regex; optimista).

Invariantes:
- Toda cifra sale como par `n/d = x.x%`; un denominador cero sale `0/0 = sin
  filas`. Nunca un porcentaje suelto.
- Sale con 0 al imprimir, con 2 si un fichero no pasa la validación o un estrato
  no exento no llega a 30 etiquetas.

Spec: `docs/superpowers/specs/2026-09-24-unidad-p5-clasificador-design.md`.
"""

from __future__ import annotations

import sys

from boe_agent.dominio.clasificador_ruta import (
    ORDEN_CLASES, METODO, VERSION, evaluar,
)
from boe_agent.dominio.ruta_concesion import ConjuntoSinEtiquetar, Par, cargar_etiquetas, cargar_prueba


def formatear_par(p: Par) -> str:
    """`n/d = x.x%`, o `0/0 = sin filas`: el par siempre delante."""
    if not p.denominador:
        return f"{p.numerador}/{p.denominador} = sin filas"
    return f"{p.numerador}/{p.denominador} = {p.porcentaje:.1f}%"


def informar(titulo: str, evaluaciones) -> None:
    """Imprime un bloque: su título y, por estrato, la matriz, precisión y
    exhaustividad por clase, y la cuota directa etiquetada frente a la predicha.
    Un estrato sin filas imprime sólo `<estrato>: 0 convocatorias (sin filas)`."""
    total = next(e.filas for e in evaluaciones if e.estrato == "TODOS")
    print(f"{titulo}: {total} convocatorias")
    for e in evaluaciones:
        if not e.filas:
            print(f"  {e.estrato}: 0 convocatorias (sin filas)")
            continue
        print(f"  {e.estrato}: {e.filas} convocatorias")
        print("    matriz (fila = etiquetada, columna = predicha): " + " · ".join(ORDEN_CLASES))
        for a in ORDEN_CLASES:
            print(f"      {a}: " + " · ".join(str(e.matriz[(a, b)]) for b in ORDEN_CLASES))
        for clase in ORDEN_CLASES:
            print(
                f"    {clase}: precisión {formatear_par(e.precision[clase])}"
                f" · exhaustividad {formatear_par(e.exhaustividad[clase])}"
            )
        print(
            f"    directa etiquetada {formatear_par(e.directa_etiquetada)}"
            f" · predicha {formatear_par(e.directa_predicha)}"
        )


def _medir(nombre: str, cargar):
    try:
        return evaluar(cargar())
    except (ValueError, ConjuntoSinEtiquetar) as exc:
        print(f"no se puede evaluar el conjunto de {nombre}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _main() -> None:
    """Imprime la medida de prueba y después la de desarrollo. Sin conexión,
    sin migraciones, sin red.

    Por qué: la medida de prueba es la única que vale para `regex-v1` (DP5-5);
    la de desarrollo sale después y dice que es optimista."""
    prueba = _medir("prueba", cargar_prueba)
    desarrollo = _medir("desarrollo", cargar_etiquetas)
    print(f"clasificador: {METODO} {VERSION}")
    informar(f"prueba (medida única de {VERSION})", prueba)
    informar("desarrollo (vista al escribir la regex; optimista)", desarrollo)


if __name__ == "__main__":
    _main()
```

Note: `ConjuntoSinEtiquetar` subclasses `ErrorIngesta`, which is a plain `Exception` and not a `ValueError` (`dominio/errores.py:9`). The loaders raise `ValueError` and `conjunto_evaluable` raises `ConjuntoSinEtiquetar`, so the tuple needs both.

- [ ] **Step 4: Update `NUMEROS` and `AGENTS.md`** as listed under **Files**.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest -q tests/comandos/test_evaluar_ruta.py tests/apoyo/test_puntos_de_entrada.py`
Expected: all PASS. **Do not run `python -m boe_agent.comandos.evaluar_ruta` by hand.** Its first real run is Task 6's.

- [ ] **Step 6: Commit**

```bash
git add src/boe_agent/comandos/evaluar_ruta.py tests/comandos/test_evaluar_ruta.py tests/apoyo/test_puntos_de_entrada.py AGENTS.md
git -c user.name=AndresRubio -c user.email=2109109+AndresRubio@users.noreply.github.com commit -m "P5, tarea 5: evaluar_ruta, el decimoctavo punto de entrada y el noveno de sólo lectura: sin conexión, dos bloques (prueba primero), pares n/d y 0/0 = sin filas, salida 2 con un fichero inservible; AGENTS.md dice dieciocho

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: The one scoring run, the pin, and the documents (the controller)

**Files:**
- Modify: `tests/dominio/test_clasificador_ruta.py`, adding the pinned matrix.
- Modify:
  - `PROGRESS.md`: §35 above §34, plus the header history and the test-suite line;
  - `docs/superpowers/specs/postproceso/IMPLEMENTATION-ORDER.md`: the P5 status, and a note superseding "waits for more data";
  - `docs/superpowers/specs/postproceso/03-clasificacion.md`: the current status;
  - `docs/superpowers/specs/estado-actual.md`: a P5 row in the "Built" table, and the P5 paragraph.

- [ ] **Step 1: Check the order.** Run `git log --format='%h %s' -- src/boe_agent/datos/ruta_concesion_prueba.csv src/boe_agent/dominio/clasificador_ruta.py`. The Task 2 labelling commit must be older than the Task 3 commit (spec C2). Record both hashes.

- [ ] **Step 2: The one scoring run.**

```bash
uv run python -m boe_agent.comandos.evaluar_ruta | tee $S/evaluar_ruta_regex-v1.txt
```

Expected: exit 0 and two blocks. This is regex-v1's held-out score, and it is never re-run to tune the regex.

- [ ] **Step 3: Pin the held-out matrix.** Print it with this snippet:

```bash
uv run python -c "
from boe_agent.dominio.clasificador_ruta import evaluar
from boe_agent.dominio.ruta_concesion import cargar_prueba
for e in evaluar(cargar_prueba()):
    print(repr(e.estrato), {k: v for k, v in e.matriz.items() if v})
"
```

Paste its output into this test (append to `tests/dominio/test_clasificador_ruta.py`):

```python
#: La matriz de prueba de regex-v1, de la única medición (P5, tarea 6). Sólo celdas
#: no nulas. Una versión nueva no hereda esta medida (DP5-5): su prueba es la de
#: otros meses (DP5-9).
MATRIZ_PRUEBA = {
    "regex-v1": {
        # "<estrato>": {("<etiquetada>", "<predicha>"): n, ...},   # pasted from Step 3
    },
}


def test_la_matriz_de_prueba_de_la_version_vigente_esta_fijada():
    fijada = MATRIZ_PRUEBA.get(VERSION)
    if fijada is None:
        # Una versión nueva no reclama la medida de prueba de regex-v1.
        assert VERSION != "regex-v1"
        return
    medida = {e.estrato: {k: v for k, v in e.matriz.items() if v} for e in evaluar(cargar_prueba())}
    assert medida == fijada
```

Then change one pattern in a scratch copy, confirm the test goes red, and restore.

- [ ] **Step 4: Documents.** `PROGRESS.md` §35 carries:
  - what was built;
  - the held-out agreement from Task 2;
  - the held-out score per stratum (precision and recall for `concesion_directa`, and the direct share labelled against predicted), quoted from `$S/evaluar_ruta_regex-v1.txt`;
  - whether the error differs across strata (the roadmap's question), with the n per stratum;
  - the development score, labelled optimistic;
  - the order evidence from Step 1;
  - the draw's reproducibility from Task 1 Step 9: two runs, byte-identical (spec C9), and the `migracion` count before and after;
  - the open decision for the owner: is the regex adequate, or is P6 needed. No threshold is invented.

  Add dated notes in `IMPLEMENTATION-ORDER.md` (P5 built; supersedes "waits for more data"; DP5-9 later), `03-clasificacion.md` and `estado-actual.md`.

- [ ] **Step 5: Full suite.** Run `uv run pytest -q` and record the count in `PROGRESS.md`'s test-suite line. The expected count is 2,843 plus the tests this plan added.

- [ ] **Step 6: Commit** the test and the documents.
