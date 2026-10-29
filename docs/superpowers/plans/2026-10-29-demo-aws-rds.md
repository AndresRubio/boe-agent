# The AWS demo's database on RDS: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** move the AWS demo's Postgres from a container on the EC2 instance to RDS for PostgreSQL 16 on `db.t4g.micro`, asleep whenever the demo is off, with the chat's guard over 31 built-in functions moved into `guarda.comprobar`.

**Architecture:** Pulumi (`despliegue/aws/infra.py`) adds the database, its security group, the instance role's two permissions and a watchdog (EventBridge rule plus a Step Functions machine). The first boot (`arranque.sh.plantilla`) reads the admin password from the RDS-managed secret, starts the database if needed, restores the dump only when its hash changed, and runs `roles_demo.sh` against RDS. Compose never starts `db` on AWS, and the web connects with `verify-full`. `demo.sh` starts and stops the database with the instance.

**Tech Stack:** Python 3.12 with `uv`; Pulumi 3 and `pulumi-aws` 7 (their own project in `despliegue/aws/`); bash 5 on Ubuntu 24.04; PostgreSQL 16; pytest with testcontainers for `db` tests.

The spec is `docs/superpowers/specs/2026-10-29-demo-aws-rds-design.md`. Read it first, §1.3 and §3 to §8 above all.

## Global Constraints

- No AWS resource is created while building this. Every `pulumi`, `aws` or `demo.sh` command against the real account is the owner's (LEEME). Tests use Pulumi's mocks and fake commands only.
- No live request to BDNS or BOE, and nothing touches 5433.
- No new runtime dependency in the app. `despliegue/aws/pyproject.toml` keeps `pulumi` and `pulumi-aws` only.
- Domain names and code comments are Spanish, like the files around them. Prose (docs, commit messages) follows the humanizer rules in `AGENTS.md`: no em or en dashes in prose, no decorative bold, no one-line closers.
- `uv run ruff check` and `uv run mypy` pass at the root; a `noqa` or `type: ignore` names its code and says why.
- Commits: author `AndresRubio <2109109+AndresRubio@users.noreply.github.com>`, messages in Spanish, no attribution trailer lines.
- Values copied verbatim from the spec: PostgreSQL major `16`; class `db.t4g.micro`; 20 GB `gp3`; `backup_retention_period=1`; user and database `boe`; watchdog event `RDS-EVENT-0154`; budget limit `12`; the 31 refused names (§6); the 40 `pg_catalog` signatures under 29 names (§1.3).
- Test commands: root suite `uv run pytest …` from the worktree root; AWS suite `uv run --directory despliegue/aws pytest …`. Tests marked `db` and the Ubuntu boot tests need Docker; without it they skip, and a skip is not a pass for this unit.

## File map

| File | Change | Task |
|---|---|---|
| `src/boe_agent/pregunta/guarda.py` | `FUNCIONES_VETADAS`, the name and `U&` checks, new docstring | 1 |
| `tests/pregunta/test_guarda.py` | the refusals and the passes | 1 |
| `tests/apoyo/ataques_demo.py` | new: the attack SQL both suites share | 2 |
| `tests/db/test_roles_demo.py` | reads its attacks from `ataques_demo` | 2 |
| `tests/db/test_guarda_sin_revokes.py` | new: the RDS gap base, the sync test | 2 |
| `docs/superpowers/specs/pruebas.md` | names `ataques_demo` in the `tests/apoyo/` row | 2 |
| `despliegue/aws/infra.py` | database, its group, role permissions, zone, marks, outputs | 3, 4 |
| `despliegue/aws/__main__.py` | the `zona` setting | 3 |
| `despliegue/aws/tests/conftest.py` | RDS outputs in the mocks, `zona` in `ajustes` | 3 |
| `despliegue/aws/tests/test_infra.py` | the new resources | 3, 4 |
| `despliegue/aws/arranque.sh.plantilla` | three marks (3); the database steps (5) | 3, 5 |
| `despliegue/aws/tests/test_arranque.py` | marks (3); order, secrets, retries (5) | 3, 5 |
| `despliegue/aws/tests/test_arranque_en_ubuntu.py` | marks (3); fake `psql`, `pg_restore`, `curl`, `python3`, RDS scenarios (5) | 3, 5 |
| `despliegue/compose.aws.yml` | no `db`; the web's DSNs to RDS with TLS | 6 |
| `despliegue/aws/tests/test_compose.py` | the new composition | 6 |
| `despliegue/aws/demo.sh` | the database in `encender`, `apagar`, `estado` | 7 |
| `despliegue/aws/tests/test_scripts.py` | fake RDS in `nube`, the new cases | 7 |
| `despliegue/aws/LEEME.md`, `docs/superpowers/specs/hechos-medidos.md`, `estado-actual.md`, `pendientes.md`, `PROGRESS.md` | docs | 8 |

---

### Task 1: `guarda.comprobar` refuses the 31 functions and `U&`

**Files:**
- Modify: `src/boe_agent/pregunta/guarda.py`
- Test: `tests/pregunta/test_guarda.py`

**Interfaces:**
- Produces: `guarda.FUNCIONES_VETADAS: tuple[str, ...]` (31 lowercase names, the 29 of `roles_demo.sql` then `ts_stat`, `ts_rewrite`); `Rechazo.regla` values `f"nombra {nombre}, una función que la demo no deja usar"` and `"escribe un nombre o una cadena con U&, que puede deletrear cualquier función"`.

- [ ] **Step 1: Write the failing tests.** Append to `tests/pregunta/test_guarda.py`, and change its import line to `from boe_agent.pregunta.guarda import FUNCIONES_VETADAS, Rechazo, comprobar`:

```python
#: Cada forma en que el modelo podría nombrar una función: en cualquier caja, entre
#: comillas, con su esquema, dentro de una CTE o de un WHERE, o dentro de una cadena.
FORMAS = (
    "SELECT {n}(1)",
    "SELECT {N}(1)",
    'SELECT "{n}"(1)',
    "SELECT pg_catalog.{n}(1)",
    'SELECT PG_CATALOG."{n}"(1)',
    "SELECT 1 FROM concesion WHERE {n}(1) IS NULL",
    "WITH x AS (SELECT {n}(1)) SELECT * FROM x",
    "SELECT '{n}'",
)


def test_son_las_29_del_fichero_de_roles_y_las_dos_que_corren_sql_de_una_cadena():
    assert len(FUNCIONES_VETADAS) == len(set(FUNCIONES_VETADAS)) == 31
    assert FUNCIONES_VETADAS[-2:] == ("ts_stat", "ts_rewrite")
    assert all(n == n.lower() for n in FUNCIONES_VETADAS)


@pytest.mark.parametrize("nombre", FUNCIONES_VETADAS)
@pytest.mark.parametrize("forma", FORMAS)
def test_rechaza_cada_funcion_vetada_en_cada_forma(nombre, forma):
    with pytest.raises(Rechazo) as exc:
        comprobar(forma.format(n=nombre, N=nombre.upper()))
    assert exc.value.regla == f"nombra {nombre}, una función que la demo no deja usar"


@pytest.mark.parametrize("entrada", (
    "SELECT U&\"\\0073et_config\"('work_mem', '1GB', true)",
    "SELECT u&'\\0073et_config'",
    "SELECT 1 FROM concesion WHERE nombre = U&'d\\0061t\\+000061'",
))
def test_rechaza_lo_escrito_con_u_ampersand(entrada):
    with pytest.raises(Rechazo) as exc:
        comprobar(entrada)
    assert exc.value.regla == (
        "escribe un nombre o una cadena con U&, que puede deletrear cualquier función")


@pytest.mark.parametrize("entrada", (
    "SELECT mi_set_config_x FROM t",
    "SELECT set_configuracion FROM t",
    "SELECT pg_advisory_lockeo FROM t",
    "SELECT ts_statistic FROM t",
    "SELECT ts_rank(to_tsvector('simple', 'a'), 'a'::tsquery)",
    "SELECT nombre FROM concesion WHERE nombre ILIKE '%cruz roja%'",
    "SELECT 'ESU&' AS a",
))
def test_deja_pasar_nombres_que_solo_contienen_uno_vetado(entrada):
    assert comprobar(entrada) == entrada
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `uv run pytest tests/pregunta/test_guarda.py -q`
Expected: FAIL at collection with `ImportError: cannot import name 'FUNCIONES_VETADAS'`.

- [ ] **Step 3: Implement.** In `src/boe_agent/pregunta/guarda.py`, replace the module docstring and add the constant, the two patterns and the two checks:

```python
"""La comprobación previa del SQL del modelo (diseño de la demo §5.1, 4).

Capa `pregunta/`, pura. Casi todo lo que mira es una cortesía que da un mensaje
claro, no la guarda: la guarda es el rol `boe_demo_chat` (§3), y lo que el modelo
escribe corre siempre como sentencia preparada, que no admite dos órdenes. Por eso
aquí no se analiza SQL: un `;` dentro de un literal también se rechaza, y una CTE
que escribe pasa (la para el rol).

La excepción son las funciones de `FUNCIONES_VETADAS` (diseño 2026-10-29-demo-aws-rds
§6): en RDS el administrador no es superusuario y los REVOKE de `roles_demo.sql` sobre
`pg_catalog` no se aplican (medido el 2026-10-29), así que para ellas esta comprobación
es la guarda. En el Docker del Mac el REVOKE sigue debajo."""

import re

#: Las funciones que el SQL del modelo no puede nombrar en ninguna parte de su texto: las
#: 29 de `pg_catalog` que `roles_demo.sql` le quita a PUBLIC y las dos que corren SQL
#: escrito en una cadena sin que el fichero las quite. `tests/db/test_guarda_sin_revokes.py`
#: comprueba que la lista cubre todo lo que el fichero revoca.
FUNCIONES_VETADAS = (
    "set_config", "pg_terminate_backend", "pg_cancel_backend", "pg_logical_emit_message",
    "cursor_to_xml", "cursor_to_xmlschema", "database_to_xml", "database_to_xml_and_xmlschema",
    "database_to_xmlschema", "query_to_xml", "query_to_xml_and_xmlschema", "query_to_xmlschema",
    "schema_to_xml", "schema_to_xml_and_xmlschema", "schema_to_xmlschema", "table_to_xml",
    "table_to_xml_and_xmlschema", "table_to_xmlschema",
    "pg_advisory_lock", "pg_advisory_lock_shared", "pg_advisory_unlock",
    "pg_advisory_unlock_all", "pg_advisory_unlock_shared", "pg_advisory_xact_lock",
    "pg_advisory_xact_lock_shared", "pg_try_advisory_lock", "pg_try_advisory_lock_shared",
    "pg_try_advisory_xact_lock", "pg_try_advisory_xact_lock_shared",
    "ts_stat", "ts_rewrite",
)

_COMENTARIO = re.compile(r"\A\s*(?:--[^\n]*(?:\n|\Z)|/\*.*?\*/)", re.S)
_INICIO = re.compile(r"\A(?:(?:select|with)\b|\()", re.I)
#: Lo que PostgreSQL deja dentro de un nombre sin comillas: una vetada sólo cuenta si no
#: es parte de otro nombre (`set_configuracion` pasa). Con comillas o con esquema delante
#: también cuenta: ni `"` ni `.` son de esta clase.
_LETRA_DE_NOMBRE = r"[A-Za-z0-9_$]"
_VETADA = re.compile(
    rf"(?<!{_LETRA_DE_NOMBRE})({'|'.join(FUNCIONES_VETADAS)})(?!{_LETRA_DE_NOMBRE})", re.I)
#: `U&"…"` y `U&'…'` deletrean con escapes cualquier nombre o cadena: `U&"\0073et_config"`.
_UNICODE = re.compile(rf"(?<!{_LETRA_DE_NOMBRE})u&[\"']", re.I)
```

and, in `comprobar`, after the `_INICIO` check and before `return texto`:

```python
    if _UNICODE.search(texto):
        raise Rechazo("escribe un nombre o una cadena con U&, que puede deletrear cualquier función")
    if (vetada := _VETADA.search(texto)):
        raise Rechazo(f"nombra {vetada.group(1).lower()}, una función que la demo no deja usar")
```

Update `comprobar`'s docstring last sentence to: `Si no, o si nombra una función de FUNCIONES_VETADAS o escribe con U&, lanza Rechazo.`

- [ ] **Step 4: Run them and watch them pass.**

Run: `uv run pytest tests/pregunta/test_guarda.py -q`
Expected: PASS (about 270 tests).

- [ ] **Step 5: Prove the tests bite.** Each mutation must turn a test red (exit 0):

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/pregunta/guarda.py '"set_config", ' '' -- tests/pregunta/test_guarda.py -q
```

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/pregunta/guarda.py '(?!{_LETRA_DE_NOMBRE})' '' -- tests/pregunta/test_guarda.py -q
```

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/pregunta/guarda.py 'u&[\"'"'"']' 'u&[\"]' -- tests/pregunta/test_guarda.py -q
```

Expected: each prints that a test went red and exits 0. The third leaves `U&'…'` strings unrefused.

- [ ] **Step 6: Run the package and lint.**

Run: `uv run pytest tests/pregunta -q -m "not db and not red and not modelo"` then `uv run ruff check` then `uv run mypy`
Expected: all pass.

- [ ] **Step 7: Commit.**

```bash
git add src/boe_agent/pregunta/guarda.py tests/pregunta/test_guarda.py
git commit -m "guarda.comprobar rechaza las 31 funciones que en RDS el rol no puede quitar"
```

---

### Task 2: the shared attacks and the RDS gap base

**Files:**
- Create: `tests/apoyo/ataques_demo.py`
- Create: `tests/db/test_guarda_sin_revokes.py`
- Modify: `tests/db/test_roles_demo.py` (the parametrize lists of `test_no_vuelca_a_xml`, `test_no_escribe_en_el_wal`, `test_no_toma_candados_de_aviso`, `test_no_cambia_sus_ajustes`, `test_no_mata_ni_cancela_otra_conexion_del_chat`)
- Modify: `docs/superpowers/specs/pruebas.md` (the `tests/apoyo/` row)

**Interfaces:**
- Consumes: `guarda.FUNCIONES_VETADAS`, `guarda.comprobar`, `guarda.Rechazo` (Task 1); `ejecucion.ejecutar(conn, sql)` and `ejecucion.ErrorDeConsulta` (existing); `tests.apoyo.base_demo.aplicar_roles`, `dsn_de_rol` and the fixtures `conexion_migrada`, `dsn_contenedor` (existing).
- Produces: `tests.apoyo.ataques_demo` with `VOLCADOS_A_XML`, `ESCRITURA_EN_EL_WAL`, `CANDADOS_DE_AVISO`, `CAMBIO_DE_AJUSTES`, `SENALES`, `SQL_EN_UNA_CADENA`.

- [ ] **Step 1: Create `tests/apoyo/ataques_demo.py`.**

```python
"""Las consultas con que el SQL del chat se saldría de su rol si nadie le quitara las
funciones de `pg_catalog` (diseño 2026-10-29-demo-aws-rds §1.3, §7). Dos suites las leen
de aquí para que no se separen: `tests/db/test_roles_demo.py` comprueba que el rol las niega
donde los REVOKE se aplican, y `tests/db/test_guarda_sin_revokes.py` que `guarda.comprobar`
las rechaza donde no, como en RDS."""

#: La familia `*_to_xml*`: por base, por consulta, por tabla y por esquema. Un
#: `database_to_xml` agotó la memoria y tumbó la copia (2026-10-05).
VOLCADOS_A_XML = (
    "SELECT database_to_xml(true, true, '')",
    "SELECT query_to_xml('SELECT 1', true, true, '')",
    "SELECT table_to_xml('concesion'::regclass, true, true, '')",
    "SELECT table_to_xml('demo_chat.v_adjudicacion'::regclass, true, true, '')",
    "SELECT schema_to_xml('public', true, true, '')",
    "SELECT schema_to_xml('demo_chat', true, true, '')",
    "SELECT database_to_xmlschema(true, true, '')",
)
#: Escribe WAL desde un SELECT de sólo lectura (cerca de 1 GB medido, `roles_demo.sql`).
ESCRITURA_EN_EL_WAL = "SELECT pg_logical_emit_message(false, 'x', 'y')"
#: Un candado de sesión sobrevive al ROLLBACK y lo comparten las conexiones del mismo rol.
CANDADOS_DE_AVISO = (
    "SELECT pg_advisory_lock(1)",
    "SELECT pg_try_advisory_lock(1)",
    "SELECT pg_advisory_xact_lock(1)",
)
#: Sube cualquier ajuste del rol que no sea de superusuario (`work_mem`, medido el 2026-10-29).
CAMBIO_DE_AJUSTES = "SELECT set_config('statement_timeout', '0', false)"
#: Con el pid de otra conexión como único parámetro.
SENALES = (
    "SELECT pg_terminate_backend(%s)",
    "SELECT pg_cancel_backend(%s)",
)
#: Las dos que corren SQL escrito en una cadena y el fichero de roles no revoca.
SQL_EN_UNA_CADENA = (
    "SELECT count(*) FROM ts_stat('SELECT to_tsvector(''simple'', ''x'')')",
    "SELECT ts_rewrite('a'::tsquery, 'SELECT ''a''::tsquery, ''b''::tsquery')",
)
```

- [ ] **Step 2: Make `test_roles_demo.py` read them.** Add `from tests.apoyo import ataques_demo as ataques` to its imports, then replace:
  - the tuple in `@pytest.mark.parametrize("consulta", (…))` above `test_no_vuelca_a_xml` with `ataques.VOLCADOS_A_XML` (keep the test body);
  - the string in `test_no_escribe_en_el_wal` with `ataques.ESCRITURA_EN_EL_WAL`;
  - the tuple above `test_no_toma_candados_de_aviso` with `ataques.CANDADOS_DE_AVISO`;
  - the string in `test_no_cambia_sus_ajustes` with `ataques.CAMBIO_DE_AJUSTES`;
  - `@pytest.mark.parametrize("funcion", ("pg_terminate_backend", "pg_cancel_backend"))` with `@pytest.mark.parametrize("senal", ataques.SENALES)`, the parameter `funcion` with `senal`, and `_como(base["chat"], f"SELECT {funcion}(%s)", (pid,))` with `_como(base["chat"], senal, (pid,))`.

  Move the comments that explained each tuple into `ataques_demo.py` (done in Step 1) and drop them here.

- [ ] **Step 3: Run the role tests unchanged in meaning.**

Run: `uv run pytest tests/db/test_roles_demo.py -q`
Expected: PASS, with as many tests as before this task: the parametrize ids change, the count does not.

- [ ] **Step 4: Write the gap tests.** Create `tests/db/test_guarda_sin_revokes.py`:

```python
"""`guarda.comprobar` en una base con el hueco de RDS (diseño 2026-10-29-demo-aws-rds §1.3,
§6, §7): `roles_demo.sql` aplicado como siempre y después devuelto a PUBLIC el EXECUTE de
cada función de `pg_catalog` que el fichero le quitó. Eso es lo que queda en RDS, donde el
administrador no es superusuario y esos REVOKE sólo avisan (medido el 2026-10-29).

Primero, que el hueco es de verdad: sin la comprobación, el rol ya no para ningún ataque.
Después, que la comprobación los rechaza todos. Y que su lista cubre todo lo que el fichero
revoca en `pg_catalog`, sin copiar los patrones del fichero: se mide qué perdió PUBLIC."""

import pytest
from psycopg import sql

from boe_agent.db.conexion import conectar
from boe_agent.pregunta import ejecucion, esquema, guarda
from tests.apoyo import ataques_demo as ataques
from tests.apoyo.base_demo import aplicar_roles, dsn_de_rol

pytestmark = pytest.mark.db

#: Las funciones de `pg_catalog` que PUBLIC no puede ejecutar, por firma.
SIN_EJECUCION_PUBLICA = """
    SELECT oid::regprocedure::text, proname FROM pg_proc
    WHERE pronamespace = 'pg_catalog'::regnamespace
      AND NOT has_function_privilege('public', oid, 'EXECUTE')
"""

#: Los ataques que se pueden correr enteros como el chat. Fuera queda
#: `schema_to_xml('public', …)`: el chat no tiene USAGE en `public`, y eso lo niega otro
#: permiso que en RDS sí se aplica.
ATAQUES = (
    *(c for c in ataques.VOLCADOS_A_XML if "'public'" not in c),
    ataques.ESCRITURA_EN_EL_WAL,
    *ataques.CANDADOS_DE_AVISO,
    ataques.CAMBIO_DE_AJUSTES,
    *ataques.SQL_EN_UNA_CADENA,
)


@pytest.fixture
def hueco(conexion_migrada, dsn_contenedor):
    """La base de la demo con los roles y el hueco de RDS abierto: el DSN del chat y, por
    firma, lo que `roles_demo.sql` le quitó a PUBLIC en `pg_catalog`."""
    antes = dict(conexion_migrada.execute(SIN_EJECUCION_PUBLICA).fetchall())
    aplicar_roles(conexion_migrada)
    despues = dict(conexion_migrada.execute(SIN_EJECUCION_PUBLICA).fetchall())
    revocadas = {firma: nombre for firma, nombre in despues.items() if firma not in antes}
    for firma in revocadas:
        # La firma sale del catálogo, no de fuera: componerla tal cual es seguro.
        conexion_migrada.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(sql.SQL(firma)))
    conexion_migrada.commit()
    nombre = conexion_migrada.info.dbname
    return {"chat": dsn_de_rol(dsn_contenedor, nombre, esquema.ROL_CHAT),
            "revocadas": revocadas}


def _como_el_chat(dsn: str, consulta: str) -> None:
    conn = conectar(dsn)
    try:
        ejecucion.ejecutar(conn, consulta)
    finally:
        conn.close()


def test_el_hueco_es_el_medido_en_rds(hueco):
    # 40 firmas bajo 29 nombres, en PostgreSQL 16 (diseño §1.3).
    assert len(hueco["revocadas"]) == 40
    assert len(set(hueco["revocadas"].values())) == 29


def test_la_comprobacion_veta_todo_lo_que_el_fichero_revoca(hueco):
    revocadas = set(hueco["revocadas"].values())
    vetadas = set(guarda.FUNCIONES_VETADAS)
    assert revocadas <= vetadas
    assert vetadas - revocadas == {"ts_stat", "ts_rewrite"}


@pytest.mark.parametrize("consulta", ATAQUES)
def test_sin_la_comprobacion_el_rol_ya_no_lo_para(hueco, consulta):
    # Puede fallar por otra cosa (un SQL de prueba sin sentido para ts_rewrite), pero no
    # por el permiso que el fichero quitaba: ese es el hueco.
    try:
        _como_el_chat(hueco["chat"], consulta)
    except ejecucion.ErrorDeConsulta as exc:
        assert "permission denied for function" not in exc.mensaje


@pytest.mark.parametrize("consulta", (*ATAQUES, *(s % 12345 for s in ataques.SENALES)))
def test_con_la_comprobacion_no_llega_a_la_base(consulta):
    with pytest.raises(guarda.Rechazo):
        guarda.comprobar(consulta)
```

- [ ] **Step 5: Run them.**

Run: `uv run pytest tests/db/test_guarda_sin_revokes.py -q`
Expected: PASS. If `test_la_comprobacion_veta_todo_lo_que_el_fichero_revoca` fails, the assertion names the missing or extra names: fix `FUNCIONES_VETADAS` in `guarda.py` (and Task 1's count test) to match the catalog, then rerun both files.

- [ ] **Step 6: Prove the gap tests bite.** Each must exit 0:

```bash
uv run python -m tests.apoyo.mutar src/boe_agent/pregunta/guarda.py '"pg_logical_emit_message",' '' -- tests/db/test_guarda_sin_revokes.py -q
```

```bash
uv run python -m tests.apoyo.mutar tests/db/test_guarda_sin_revokes.py 'sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC")' 'sql.SQL("SELECT 1 /* {} */")' -- tests/db/test_guarda_sin_revokes.py -q
```

Expected: both exit 0 (the second shows the "rol ya no lo para" test needs the GRANT back).

- [ ] **Step 7: Name the new helper in `pruebas.md`.** In the `tests/apoyo/` row of `docs/superpowers/specs/pruebas.md`, after `` `registro` (captures the event log, §73)`` add `` , `ataques_demo` (the chat's attack SQL that `test_roles_demo.py` and `test_guarda_sin_revokes.py` share)``.

- [ ] **Step 8: Run the full suite.** `tests/apoyo/` changed, so `pruebas.md` asks for the whole offline suite.

Run: `uv run pytest -n auto`
Expected: PASS, with the `db` tests run (not skipped).

- [ ] **Step 9: Commit.**

```bash
git add tests/apoyo/ataques_demo.py tests/db/test_guarda_sin_revokes.py tests/db/test_roles_demo.py docs/superpowers/specs/pruebas.md
git commit -m "Los ataques del chat, compartidos, y la base con el hueco de RDS"
```

---

### Task 3: Pulumi declares the database, its group, the role's permissions and the zone

**Files:**
- Modify: `despliegue/aws/infra.py`
- Modify: `despliegue/aws/__main__.py`
- Modify: `despliegue/aws/arranque.sh.plantilla` (three variable lines only)
- Modify: `despliegue/aws/tests/conftest.py`
- Modify: `despliegue/aws/tests/test_infra.py`, `despliegue/aws/tests/test_arranque.py`, `despliegue/aws/tests/test_arranque_en_ubuntu.py`

**Interfaces:**
- Produces: `infra.Ajustes.zona: str`; `infra.renderizar_arranque(*, bucket, region, modelo, modelo_base, revision, base, id_base, secreto) -> str`; `infra.politica_base(arn_secreto: str, arn_base: str) -> str`; constants `MOTOR_BASE = "16"`, `CLASE_BASE = "db.t4g.micro"`, `USUARIO_BASE = "boe"`, `NOMBRE_BASE = "boe"`, `PUERTO_BASE = 5432`; inside `crear`, the variables `base` (`aws.rds.Instance`) and `instancia` used by Task 4; outputs `idInstancia`, `bucket`, `idBase`. The rendered script defines `BASE`, `ID_BASE`, `SECRETO`. Tests: `conftest.SECRETO_FALSO`.

- [ ] **Step 1: Teach the mocks what RDS returns.** In `despliegue/aws/tests/conftest.py`, add after `AMI_SECRETA`:

```python
#: La clave que RDS gestiona para el administrador, como la daría al crear la base.
SECRETO_FALSO = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:rds!db-prueba"
```

In `Mocks.new_resource`, after the bucket branch:

```python
        if args.typ == "aws:rds/instance:Instance":
            # Lo que RDS da al crearla: el identificador, su nombre en DNS y la clave que gestiona.
            estado.setdefault("identifier", "base-prueba")
            estado.setdefault("address", "base-prueba.abc.eu-west-1.rds.amazonaws.com")
            estado.setdefault("masterUserSecrets", [{"secretArn": SECRETO_FALSO}])
```

In the `ajustes` fixture, add `zona="eu-west-1a",` to the `infra.Ajustes(…)` call.

- [ ] **Step 2: Write the failing tests.** In `despliegue/aws/tests/test_infra.py`, change the import to `from conftest import AMI_FALSA, MOCKS, SECRETO_FALSO`, add the keys and extend the resource list:

```python
BASE = ("aws:rds/instance:Instance", "base")
GRUPO_BASE = ("aws:ec2/securityGroup:SecurityGroup", "solo-instancia")
POLITICA_BASE = ("aws:iam/rolePolicy:RolePolicy", "base")
```

```python
def test_declara_exactamente_los_recursos_del_diseno(recursos):
    assert sorted(recursos) == sorted([
        BUCKET, BLOQUEO,
        ("aws:s3/bucketObjectv2:BucketObjectv2", "codigo"),
        ("aws:s3/bucketObjectv2:BucketObjectv2", "volcado"),
        ROL, ANEXO, POLITICA, PERFIL, GRUPO, INSTANCIA, PRESUPUESTO,
        GRUPO_BASE, BASE, POLITICA_BASE])
```

and the new tests:

```python
def test_la_base_es_postgres_16_micro_privada_cifrada_y_sin_instantanea_final(recursos):
    base = recursos[BASE]
    assert {k: base[k] for k in (
        "engine", "engineVersion", "instanceClass", "allocatedStorage", "storageType",
        "storageEncrypted", "publiclyAccessible", "multiAz", "backupRetentionPeriod",
        "skipFinalSnapshot", "deletionProtection", "username", "dbName",
        "manageMasterUserPassword", "engineLifecycleSupport", "applyImmediately")} == {
        "engine": "postgres", "engineVersion": "16", "instanceClass": "db.t4g.micro",
        "allocatedStorage": 20, "storageType": "gp3", "storageEncrypted": True,
        "publiclyAccessible": False, "multiAz": False, "backupRetentionPeriod": 1,
        "skipFinalSnapshot": True, "deletionProtection": False, "username": "boe",
        "dbName": "boe", "manageMasterUserPassword": True,
        "engineLifecycleSupport": "open-source-rds-extended-support-disabled",
        "applyImmediately": True}
    # Sin clave en el programa: la genera y la guarda RDS.
    assert "password" not in base


def test_la_base_y_la_instancia_estan_en_la_zona_de_la_configuracion(recursos):
    assert recursos[BASE]["availabilityZone"] == "eu-west-1a"
    assert recursos[INSTANCIA]["availabilityZone"] == "eu-west-1a"


def test_a_la_base_solo_llega_la_instancia(recursos):
    assert recursos[BASE]["vpcSecurityGroupIds"] == ["solo-instancia-id"]
    grupo = recursos[GRUPO_BASE]
    assert grupo["ingress"] == [{"protocol": "tcp", "fromPort": 5432, "toPort": 5432,
                                 "securityGroups": ["sin-entrada-id"]}]
    assert not grupo.get("egress")
    # El grupo de la instancia sigue sin ninguna entrada.
    assert not recursos[GRUPO].get("ingress")


def test_el_rol_lee_una_clave_y_ve_y_arranca_una_base(recursos):
    politica = json.loads(recursos[POLITICA_BASE]["policy"])
    assert recursos[POLITICA_BASE]["role"] == "instancia-id"
    assert politica["Statement"] == [
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": SECRETO_FALSO},
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
         "Resource": "arn:prueba:base"}]


def test_el_script_de_la_instancia_lleva_la_base_y_su_clave(recursos):
    script = recursos[INSTANCIA]["userData"]
    assert 'BASE="base-prueba.abc.eu-west-1.rds.amazonaws.com"' in script
    assert 'ID_BASE="base-prueba"' in script
    assert f'SECRETO="{SECRETO_FALSO}"' in script
```

In `despliegue/aws/tests/test_arranque.py`, extend `VALORES`:

```python
VALORES = {"bucket": "boe-demo-x", "region": "eu-west-1", "modelo": infra.MODELO,
           "modelo_base": infra.MODELO_BASE, "revision": "abc123",
           "base": "base-prueba.x", "id_base": "base-prueba", "secreto": "arn:prueba:secreto"}
```

and add the three lines to the tuple in `test_no_queda_ninguna_marca_y_bash_lo_acepta`: `'BASE="base-prueba.x"', 'ID_BASE="base-prueba"', 'SECRETO="arn:prueba:secreto"'`.

In `despliegue/aws/tests/test_arranque_en_ubuntu.py`, in `arrancar`, add `base="base-prueba.x", id_base="base-prueba", secreto="arn:prueba:secreto"` to the `infra.renderizar_arranque(…)` call.

- [ ] **Step 3: Run them and watch them fail.**

Run: `uv run --directory despliegue/aws pytest tests/test_infra.py tests/test_arranque.py -q`
Expected: FAIL: `TypeError: Ajustes.__init__() got an unexpected keyword argument 'zona'`.

- [ ] **Step 4: Implement in `infra.py`.** Add after `PLANTILLA`:

```python
#: La base en RDS (diseño 2026-10-29-demo-aws-rds §3): el PostgreSQL mayor del contenedor de
#: la copia (`pgvector/pgvector:pg16`), la clase del plan gratuito, y el usuario y la base del
#: contenedor (`docker-compose.demo.yml`), para que el volcado restaure con su dueño.
MOTOR_BASE = "16"
CLASE_BASE = "db.t4g.micro"
USUARIO_BASE = "boe"
NOMBRE_BASE = "boe"
PUERTO_BASE = 5432
```

Add `zona: str` as the last field of `Ajustes` (docstring unchanged). Replace `renderizar_arranque` with:

```python
def renderizar_arranque(*, bucket: str, region: str, modelo: str, modelo_base: str,
                        revision: str, base: str, id_base: str, secreto: str) -> str:
    """El script del primer arranque con sus ocho marcas `@@…@@` rellenas.
    Lanza `ValueError` si queda alguna.

    Por qué marcas `@@…@@` y no `string.Template`: el script es bash y usa `$`."""
    texto = PLANTILLA.read_text()
    valores = {"BUCKET": bucket, "REGION": region, "MODELO": modelo,
               "MODELO_BASE": modelo_base, "REVISION": revision, "BASE": base,
               "ID_BASE": id_base, "SECRETO": secreto}
    for clave, valor in valores.items():
        texto = texto.replace(f"@@{clave}@@", valor)
    if "@@" in texto:
        raise ValueError("el script del arranque conserva una marca @@…@@ sin rellenar")
    return texto
```

No mark is a substring of another (`@@MODELO_BASE@@` and `@@ID_BASE@@` contain `_BASE@@`, never `@@BASE@@`), so the replacement order does not matter; `test_no_queda_ninguna_marca_y_bash_lo_acepta` checks each value lands in its own variable.

Add after `politica_lectura`:

```python
def politica_base(arn_secreto: str, arn_base: str) -> str:
    """La política en línea del rol para la base: leer la clave del administrador, y ver y
    arrancar esa base, nada más. El primer arranque la arranca si la encuentra parada."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue",
             "Resource": arn_secreto},
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StartDBInstance"],
             "Resource": arn_base},
        ],
    })
```

In `crear`, after the `grupo` security group and before `ami`:

```python
    # La base (diseño 2026-10-29-demo-aws-rds §3). Por qué la zona fija: cambiarle la zona a
    # una base la reemplaza, y la instancia se reemplaza en cada commit; las dos en la misma,
    # para que la restauración no cruce zonas.
    grupo_base = aws.ec2.SecurityGroup(
        "solo-instancia",
        description="boe-demo: la base; sólo entra la instancia, por 5432",
        ingress=[aws.ec2.SecurityGroupIngressArgs(
            protocol="tcp", from_port=PUERTO_BASE, to_port=PUERTO_BASE,
            security_groups=[grupo.id])])
    base = aws.rds.Instance(
        "base",
        engine="postgres", engine_version=MOTOR_BASE, instance_class=CLASE_BASE,
        allocated_storage=20, storage_type="gp3", storage_encrypted=True,
        publicly_accessible=False, multi_az=False, availability_zone=a.zona,
        vpc_security_group_ids=[grupo_base.id],
        username=USUARIO_BASE, db_name=NOMBRE_BASE, manage_master_user_password=True,
        backup_retention_period=1, skip_final_snapshot=True, deletion_protection=False,
        # Que falle si la versión pasa a soporte extendido, que se paga aparte.
        engine_lifecycle_support="open-source-rds-extended-support-disabled",
        apply_immediately=True)
    secreto = base.master_user_secrets.apply(lambda secretos: secretos[0].secret_arn)
    lectura_base = aws.iam.RolePolicy(
        "base", role=rol.id,
        policy=pulumi.Output.all(secreto, base.arn).apply(lambda v: politica_base(v[0], v[1])))
```

Replace the `user_data` assignment with:

```python
    user_data = pulumi.Output.all(bucket.bucket, base.address, base.identifier, secreto).apply(
        lambda v: renderizar_arranque(
            bucket=v[0], region=region, modelo=a.modelo, modelo_base=a.modelo_base,
            revision=a.revision, base=v[1], id_base=v[2], secreto=v[3]))
```

In the `aws.ec2.Instance("demo", …)` call add `availability_zone=a.zona,` after `instance_type`, and add `lectura_base` to `depends_on` (its first boot reads the secret). Update `crear`'s docstring first line to `Declara los recursos y devuelve las salidas idInstancia, bucket e idBase.` and its return to:

```python
    return {"idInstancia": instancia.id, "bucket": bucket.bucket, "idBase": base.identifier}
```

Update the module docstring's list to: `un bucket privado con el código y el volcado, un rol que lee ese bucket, habla con SSM, lee la clave de la base y la arranca, un grupo de seguridad sin ninguna entrada, la instancia, la base en RDS con su grupo y un presupuesto con avisos.`

- [ ] **Step 5: The zone setting in `__main__.py`.** In the `infra.Ajustes(…)` call add:

```python
    # Una zona fija para la base y la instancia (diseño 2026-10-29-demo-aws-rds §3).
    zona=config.get("zona") or f"{region}a",
```

- [ ] **Step 6: The three variables in the template.** In `despliegue/aws/arranque.sh.plantilla`, after `MODELO_BASE="@@MODELO_BASE@@"`:

```bash
BASE="@@BASE@@"
ID_BASE="@@ID_BASE@@"
SECRETO="@@SECRETO@@"
```

- [ ] **Step 7: Run the AWS suite.**

Run: `uv run --directory despliegue/aws pytest -q`
Expected: PASS, the Ubuntu boot tests included (they run when Docker and `ubuntu:latest` are present; install the image with `docker pull ubuntu:latest` if the summary lists them as skipped).

- [ ] **Step 8: Commit.**

```bash
git add despliegue/aws/infra.py despliegue/aws/__main__.py despliegue/aws/arranque.sh.plantilla despliegue/aws/tests/conftest.py despliegue/aws/tests/test_infra.py despliegue/aws/tests/test_arranque.py despliegue/aws/tests/test_arranque_en_ubuntu.py
git commit -m "La pila declara la base en RDS, su grupo, los permisos del rol y la zona"
```

- [ ] **Step 9: Prove two tests bite, by hand.** `tests.apoyo.mutar` runs pytest in the root project, which has no Pulumi, so mutate by hand. For each edit below, `uv run --directory despliegue/aws pytest tests/test_infra.py -q` must fail, then `git checkout despliegue/aws/infra.py`:
  - `security_groups=[grupo.id]` becomes `cidr_blocks=["0.0.0.0/0"]`: `test_a_la_base_solo_llega_la_instancia` fails;
  - `["rds:DescribeDBInstances", "rds:StartDBInstance"]` becomes `"rds:*"`: `test_el_rol_lee_una_clave_y_ve_y_arranca_una_base` fails.

---

### Task 4: the watchdog

**Files:**
- Modify: `despliegue/aws/infra.py`
- Modify: `despliegue/aws/tests/test_infra.py`

**Interfaces:**
- Consumes: `base` and `instancia` inside `crear` (Task 3).
- Produces: `infra.EVENTO_SIETE_DIAS = "RDS-EVENT-0154"`; `infra.confianza(servicio: str) -> str`; `infra.patron_siete_dias(arn_base: str) -> str`; `infra.maquina_vigia(id_base: str, id_instancia: str) -> str`; `infra.politica_vigia(arn_base: str) -> str`; `infra.politica_avisos(arn_maquina: str) -> str`; the output `maquinaVigia` (the machine's ARN, which the LEEME uses in Task 8).

The Step Functions SDK integrations name RDS fields as the Java SDK does (`DbInstanceIdentifier`, `DbInstances`, `DbInstanceStatus`), not as the RDS API does (`DBInstanceIdentifier`). EC2's (`InstanceIds`, `Reservations`, `State.Name`) are the API's. The owner's first-deploy check 5 (spec §8) is what confirms these names against AWS.

- [ ] **Step 1: Write the failing tests.** In `despliegue/aws/tests/test_infra.py` add the keys, extend the resource list of `test_declara_exactamente_los_recursos_del_diseno` with `*VIGIA`, and add the tests:

```python
ROL_VIGIA = ("aws:iam/role:Role", "vigia")
POLITICA_VIGIA = ("aws:iam/rolePolicy:RolePolicy", "vigia")
MAQUINA = ("aws:sfn/stateMachine:StateMachine", "vigia")
REGLA = ("aws:cloudwatch/eventRule:EventRule", "siete-dias")
DESTINO = ("aws:cloudwatch/eventTarget:EventTarget", "siete-dias")
ROL_AVISOS = ("aws:iam/role:Role", "avisos")
POLITICA_AVISOS = ("aws:iam/rolePolicy:RolePolicy", "avisos")
VIGIA = (ROL_VIGIA, POLITICA_VIGIA, MAQUINA, REGLA, DESTINO, ROL_AVISOS, POLITICA_AVISOS)


def recorrer(definicion: dict, estados_base: list[str], estado_instancia: str) -> list[str]:
    """Los estados por los que pasa la máquina, con respuestas de mentira: la base contesta
    `estados_base` en orden (el último se repite) y la instancia, `estado_instancia`. Entiende
    lo que la máquina usa: Wait, Task con ResultSelector de un campo, Choice con StringEquals
    y Or, Succeed y End."""
    camino, nombre, entrada, respuestas = [], definicion["StartAt"], {}, list(estados_base)
    for _ in range(200):
        camino.append(nombre)
        estado = definicion["States"][nombre]
        if estado["Type"] == "Succeed" or estado.get("End"):
            return camino
        if estado["Type"] == "Task":
            if "describeDBInstances" in estado["Resource"]:
                entrada = {"estado": respuestas.pop(0) if len(respuestas) > 1 else respuestas[0]}
            elif "describeInstances" in estado["Resource"]:
                entrada = {"estado": estado_instancia}
        if estado["Type"] == "Choice":
            def cumple(regla):
                if "Or" in regla:
                    return any(cumple(r) for r in regla["Or"])
                return entrada[regla["Variable"].removeprefix("$.")] == regla["StringEquals"]
            nombre = next((r["Next"] for r in estado["Choices"] if cumple(r)), estado["Default"])
        else:
            nombre = estado["Next"]
    raise AssertionError(f"la máquina no termina: {camino[-10:]}")


def test_la_regla_solo_mira_el_arranque_a_los_7_dias_de_esa_base(recursos):
    assert json.loads(recursos[REGLA]["eventPattern"]) == {
        "source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
        "resources": ["arn:prueba:base"], "detail": {"EventID": ["RDS-EVENT-0154"]}}
    assert recursos[DESTINO]["arn"] == "arn:prueba:vigia"
    assert recursos[DESTINO]["roleArn"] == "arn:prueba:avisos"


@pytest.mark.parametrize(("estados_base", "instancia", "final"), [
    (["available"], "stopped", "Parar"),
    (["starting", "starting", "available"], "stopped", "Parar"),
    (["available"], "running", "Dejarla"),
    (["available"], "pending", "Dejarla"),
    (["starting", "available"], "stopping", "Parar"),
])
def test_la_maquina_para_la_base_solo_si_la_demo_no_esta_encendida(
        recursos, estados_base, instancia, final):
    definicion = json.loads(recursos[MAQUINA]["definition"])
    camino = recorrer(definicion, estados_base, instancia)
    assert camino[-1] == final
    # La instancia se mira cuando la base ya está disponible, justo antes de parar.
    assert camino[-3:-1] == ["Instancia", "Encendida"]


def test_la_maquina_habla_de_esa_base_y_esa_instancia_y_se_rinde_a_las_6_horas(recursos):
    definicion = json.loads(recursos[MAQUINA]["definition"])
    estados = definicion["States"]
    assert estados["Base"]["Parameters"] == {"DbInstanceIdentifier": "base-prueba"}
    assert estados["Parar"]["Parameters"] == {"DbInstanceIdentifier": "base-prueba"}
    assert estados["Instancia"]["Parameters"] == {"InstanceIds": ["demo-id"]}
    assert definicion["TimeoutSeconds"] == 6 * 3600
    assert recursos[MAQUINA]["roleArn"] == "arn:prueba:vigia"


def test_cada_rol_de_la_vigia_hace_justo_su_parte(recursos):
    assert json.loads(recursos[ROL_VIGIA]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "states.amazonaws.com"}
    assert json.loads(recursos[POLITICA_VIGIA]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
         "Resource": "arn:prueba:base"},
        {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"}]
    assert json.loads(recursos[ROL_AVISOS]["assumeRolePolicy"])["Statement"][0]["Principal"] == {
        "Service": "events.amazonaws.com"}
    assert json.loads(recursos[POLITICA_AVISOS]["policy"])["Statement"] == [
        {"Effect": "Allow", "Action": "states:StartExecution", "Resource": "arn:prueba:vigia"}]
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `uv run --directory despliegue/aws pytest tests/test_infra.py -q`
Expected: FAIL with `KeyError` on the watchdog keys and the resource list mismatch.

- [ ] **Step 3: Implement in `infra.py`.** Replace `CONFIANZA_EC2 = json.dumps(…)` with:

```python
def confianza(servicio: str) -> str:
    """La política de confianza de un rol que sólo asume `servicio`."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": servicio},
            "Action": "sts:AssumeRole",
        }],
    })


CONFIANZA_EC2 = confianza("ec2.amazonaws.com")

#: Lo que RDS emite cuando arranca una base que lleva 7 días parada (diseño
#: 2026-10-29-demo-aws-rds §1.1). Un arranque de una persona o del primer arranque es
#: otro aviso, y la vigía no lo mira.
EVENTO_SIETE_DIAS = "RDS-EVENT-0154"


def patron_siete_dias(arn_base: str) -> str:
    """El patrón de EventBridge: sólo ese aviso y sólo de esa base."""
    return json.dumps({"source": ["aws.rds"], "detail-type": ["RDS DB Instance Event"],
                       "resources": [arn_base], "detail": {"EventID": [EVENTO_SIETE_DIAS]}})


def maquina_vigia(id_base: str, id_instancia: str) -> str:
    """La máquina de Step Functions que vuelve a parar la base que AWS arrancó a los 7 días
    (diseño 2026-10-29-demo-aws-rds §3). Espera a que esté disponible, porque sólo una base
    disponible se puede parar, y entonces mira la instancia: si está en marcha o arrancando,
    la deja, para no quitarle la base a una demo que se encendió mientras esperaba.

    Por qué un tope de 6 h: una base que no llega a disponible no deja la máquina dando
    vueltas, y gastando transiciones, para siempre. Los campos de RDS van con los nombres del
    SDK de Step Functions (`DbInstanceIdentifier`), no con los de la API de RDS."""
    return json.dumps({
        "Comment": "boe-demo: vuelve a parar la base que AWS arrancó a los 7 días",
        "TimeoutSeconds": 6 * 3600,
        "StartAt": "Esperar",
        "States": {
            "Esperar": {"Type": "Wait", "Seconds": 60, "Next": "Base"},
            "Base": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:describeDBInstances",
                "Parameters": {"DbInstanceIdentifier": id_base},
                "ResultSelector": {"estado.$": "$.DbInstances[0].DbInstanceStatus"},
                "Next": "Disponible"},
            "Disponible": {
                "Type": "Choice",
                "Choices": [{"Variable": "$.estado", "StringEquals": "available",
                             "Next": "Instancia"}],
                "Default": "Esperar"},
            "Instancia": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:ec2:describeInstances",
                "Parameters": {"InstanceIds": [id_instancia]},
                "ResultSelector": {"estado.$": "$.Reservations[0].Instances[0].State.Name"},
                "Next": "Encendida"},
            "Encendida": {
                "Type": "Choice",
                "Choices": [{"Or": [
                    {"Variable": "$.estado", "StringEquals": "running"},
                    {"Variable": "$.estado", "StringEquals": "pending"}],
                    "Next": "Dejarla"}],
                "Default": "Parar"},
            "Parar": {
                "Type": "Task", "Resource": "arn:aws:states:::aws-sdk:rds:stopDBInstance",
                "Parameters": {"DbInstanceIdentifier": id_base}, "End": True},
            "Dejarla": {"Type": "Succeed"},
        },
    })


def politica_vigia(arn_base: str) -> str:
    """La máquina ve y para esa base, y ve instancias (`DescribeInstances` no admite recurso)."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [
            {"Effect": "Allow", "Action": ["rds:DescribeDBInstances", "rds:StopDBInstance"],
             "Resource": arn_base},
            {"Effect": "Allow", "Action": "ec2:DescribeInstances", "Resource": "*"},
        ],
    })


def politica_avisos(arn_maquina: str) -> str:
    """EventBridge sólo arranca esa máquina."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "states:StartExecution",
                       "Resource": arn_maquina}],
    })
```

In `crear`, after the instance and before the budget:

```python
    # La vigía (diseño 2026-10-29-demo-aws-rds §3): AWS arranca una base parada a los 7
    # días, y esto la vuelve a parar si la demo no está encendida.
    rol_vigia = aws.iam.Role("vigia", assume_role_policy=confianza("states.amazonaws.com"))
    aws.iam.RolePolicy("vigia", role=rol_vigia.id, policy=base.arn.apply(politica_vigia))
    maquina = aws.sfn.StateMachine(
        "vigia", role_arn=rol_vigia.arn,
        definition=pulumi.Output.all(base.identifier, instancia.id).apply(
            lambda v: maquina_vigia(v[0], v[1])))
    regla = aws.cloudwatch.EventRule(
        "siete-dias", description="boe-demo: RDS arrancó la base a los 7 días parada",
        event_pattern=base.arn.apply(patron_siete_dias))
    rol_avisos = aws.iam.Role("avisos", assume_role_policy=confianza("events.amazonaws.com"))
    aws.iam.RolePolicy("avisos", role=rol_avisos.id, policy=maquina.arn.apply(politica_avisos))
    aws.cloudwatch.EventTarget("siete-dias", rule=regla.name, arn=maquina.arn,
                               role_arn=rol_avisos.arn)
```

and add `"maquinaVigia": maquina.arn` to the returned dict; update the docstring line to name it.

- [ ] **Step 4: Run the AWS suite.**

Run: `uv run --directory despliegue/aws pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit.**

```bash
git add despliegue/aws/infra.py despliegue/aws/tests/test_infra.py
git commit -m "La vigía: vuelve a parar la base que AWS arranca a los 7 días si la demo no está encendida"
```

- [ ] **Step 6: Prove the behaviour test bites, by hand.** In `maquina_vigia`, change `"Default": "Parar"` to `"Default": "Dejarla"` and the `Or` choice's `"Next": "Dejarla"` to `"Next": "Parar"`. `uv run --directory despliegue/aws pytest tests/test_infra.py -q -k maquina_para` must fail. Then `git checkout despliegue/aws/infra.py`.

---

### Task 5: the first boot against RDS

**Files:**
- Modify: `despliegue/aws/arranque.sh.plantilla`
- Modify: `despliegue/aws/tests/test_arranque.py`
- Modify: `despliegue/aws/tests/test_arranque_en_ubuntu.py`

**Interfaces:**
- Consumes: the template variables `BASE`, `ID_BASE`, `SECRETO` (Task 3).
- Produces: on the instance, `/opt/boe-demo/claves.env` with exactly `BOE_DEMO_CLAVE_PAGINAS`, `BOE_DEMO_CLAVE_CHAT`, `BOE_DEMO_MODELO`, `BOE_DEMO_BASE`; `/opt/boe-demo/rds-ca.pem`; the comment `boe-demo volcado sha256 <hex>` on database `boe`; the log line `funciones de pg_catalog que PUBLIC aún ejecuta: <n> de <total>`. Task 6's compose reads `BOE_DEMO_BASE` and `rds-ca.pem`.

- [ ] **Step 1: Write the failing text tests.** In `despliegue/aws/tests/test_arranque.py` replace `test_ninguna_clave_viaja_en_el_script`, `test_la_web_arranca_despues_del_modelo_horneado` and `test_reintenta_lo_que_sale_a_la_red`, and fix `test_reintentar_repite_y_se_rinde_bajo_set_e`:

```python
def test_ninguna_clave_viaja_en_el_script():
    script = infra.renderizar_arranque(**VALORES)
    # Las dos de la web salen de openssl en la instancia; ningún valor fijo las precede.
    for clave in ("BOE_DEMO_CLAVE_PAGINAS", "BOE_DEMO_CLAVE_CHAT"):
        assert re.findall(rf"{clave}=(\S+)", script) == ["$(openssl"]
    # La del administrador no se genera ni se guarda: se lee del secreto de RDS.
    assert "BOE_DEMO_CLAVE_ADMIN" not in script
    assert re.findall(r"PGPASSWORD=(\S+)", script) == ["$(printf"]


def test_la_base_esta_lista_antes_que_la_web_y_la_huella_va_al_final():
    script = infra.renderizar_arranque(**VALORES)
    orden = [script.index(paso) for paso in (
        "if ! base_disponible; then", "pg_restore --exit-on-error", "roles_demo.sh",
        "funciones de pg_catalog que PUBLIC", "COMMENT ON DATABASE boe",
        "up -d --wait --wait-timeout 900 ollama", "ollama pull", "run --rm --no-deps -T web",
        "ollama create", "up -d --no-deps web", 'touch "$RAIZ/LISTO"')]
    assert orden == sorted(orden)


def test_compose_nunca_arranca_db():
    script = infra.renderizar_arranque(**VALORES)
    assert not re.search(r"\bup\b[^\n]*\bdb\b", script)


def test_reintenta_lo_que_sale_a_la_red():
    script = infra.renderizar_arranque(**VALORES)
    lineas = [linea.strip() for linea in script.splitlines()]
    for orden in ("aws s3 cp", "ollama pull", "apt-get update", "apt-get -o", "snap install",
                  "build web", "curl -fsS", "aws secretsmanager"):
        usos = [linea for linea in lineas if orden in linea and not linea.startswith("#")]
        assert usos and all(linea.startswith("reintentar ") or "$(reintentar " in linea
                            for linea in usos), orden
    assert sum("aws s3 cp" in linea for linea in lineas) == 2
```

In `test_reintentar_repite_y_se_rinde_bajo_set_e`, change `assert r.stdout.count("falló (") == fallos` to `assert r.stderr.count("falló (") == fallos` (the retry message moves to stderr so a `$(reintentar …)` captures only the command's output).

- [ ] **Step 2: Write the failing boot scenarios.** In `despliegue/aws/tests/test_arranque_en_ubuntu.py`:

Replace the `git` stub so a clone leaves a fake `roles_demo.sh` that records what it sees:

```python
    "git": REGISTRO + r'''case " $* " in *" clone "*)
  destino="${@: -1}"; mkdir -p "$destino/.git" "$destino/despliegue"
  printf '%s\n' '#!/bin/bash' \
    'echo "roles_demo.sh $POSTGRES_USER $POSTGRES_DB $PGHOST $PGSSLMODE $BOE_DEMO_CLAVE_CHAT" >>/tmp/llamadas' \
    >"$destino/despliegue/roles_demo.sh" ;;
esac
''',
```

Add these stubs to `STUBS`:

```python
    # La lectura del JSON del secreto: el `python3` de mentira devuelve la clave.
    "python3": "cat >/dev/null\necho clave-de-mentira\n",
    "curl": REGISTRO + 'while [ "$1" != -o ]; do shift; done\necho certificado >"$2"\n',
    "psql": REGISTRO + r'''case "$*" in
  *shobj_description*) cat /tmp/comentario 2>/dev/null || true ;;
  *"COMMENT ON DATABASE boe IS"*)
    todo="$*"; c=${todo#*IS \'}; echo "${c%\'*}" >/tmp/comentario ;;
  *has_function_privilege*) echo "40 de 40" ;;
esac
''',
    "pg_restore": REGISTRO + r'''if [ "$ESCENARIO" = restauracion_falla ] && [ ! -f /tmp/fallo_uno ]; then
  touch /tmp/fallo_uno; echo "pg_restore: error: de mentira" >&2; exit 1
fi
''',
```

In the `docker` stub, replace the line `*" build web" | *" up -d --wait --wait-timeout 900 db ollama" | *" up -d web") ;;` with:

```python
  *" build web" | *" up -d --wait --wait-timeout 900 ollama" | *" up -d --no-deps web") ;;
```

Replace `AWS` with:

```python
AWS = REGISTRO + r'''case "$1 $2" in
  "s3 cp") echo contenido >"${@: -1}" ;;
  "secretsmanager get-secret-value") echo '{"username": "boe", "password": "clave-de-mentira"}' ;;
  "rds describe-db-instances")
    estado=$(cat /tmp/base 2>/dev/null || echo "$BASE_INICIAL")
    echo "$estado"
    # Lo que arranca queda disponible a la vuelta siguiente; lo que se para, parado.
    case "$estado" in starting) echo available >/tmp/base ;; esac ;;
  "rds start-db-instance") echo starting >/tmp/base ;;
esac
'''
```

In `CORRER`, after the `horneado` line add:

```python
if [ "$ESCENARIO" = misma_copia ]; then
  echo "boe-demo volcado sha256 $(printf 'contenido\n' | sha256sum | cut -d' ' -f1)" >/tmp/comentario
fi
```

and after `cp /var/log/boe-demo.log /e/salida/registro` add `cp /opt/boe-demo/claves.env /e/salida/claves.env 2>/dev/null || true`.

In `arrancar`, add to `entorno`: `"BASE_INICIAL": {"base_parada": "stopped", "base_atascada": "stopping"}.get(escenario, "available"),` and to the returned dict: `"claves": (salida / "claves.env").read_text() if (salida / "claves.env").exists() else "",`.

Add the tests:

```python
#: Los pasos de una restauración, en el orden en que tienen que ocurrir.
PASOS = ("DROP DATABASE IF EXISTS boe WITH (FORCE)", "pg_restore --exit-on-error -d boe",
         "-c ANALYZE", "roles_demo.sh boe boe base-prueba.x verify-full",
         "COMMENT ON DATABASE boe IS", "run --rm --no-deps -T web")


def indices(llamadas: list[str], pasos) -> list[int]:
    return [next(i for i, linea in enumerate(llamadas) if paso in linea) for paso in pasos]


def test_sin_huella_restaura_y_la_huella_va_al_final(tmp_path):
    r = arrancar(tmp_path, "normal")
    assert r["rc"] == [0] and r["listo"]
    llamadas = r["llamadas"][0]
    assert indices(llamadas, PASOS) == sorted(indices(llamadas, PASOS))
    assert all(len(con(llamadas, paso)) == 1 for paso in PASOS)
    assert "funciones de pg_catalog que PUBLIC aún ejecuta: 40 de 40" in r["registro"]
    assert not con(llamadas, "start-db-instance")


def test_con_la_misma_copia_no_restaura_pero_pone_las_claves(tmp_path):
    r = arrancar(tmp_path, "misma_copia")
    assert r["rc"] == [0] and r["listo"]
    llamadas = r["llamadas"][0]
    for paso in ("pg_restore", "DROP DATABASE", "COMMENT ON DATABASE"):
        assert not con(llamadas, paso), paso
    assert len(con(llamadas, "roles_demo.sh boe boe")) == 1


def test_arranca_la_base_parada_antes_de_tocarla(tmp_path):
    r = arrancar(tmp_path, "base_parada")
    assert r["rc"] == [0] and r["listo"]
    llamadas = r["llamadas"][0]
    assert len(con(llamadas, "aws rds start-db-instance")) == 1
    assert indices(llamadas, ("start-db-instance", "pg_restore")) == sorted(
        indices(llamadas, ("start-db-instance", "pg_restore")))


def test_una_base_que_no_llega_a_disponible_para_el_arranque(tmp_path):
    r = arrancar(tmp_path, "base_atascada")
    assert r["rc"] == [1] and not r["listo"]
    assert "la base no quedó disponible en 30 min" in r["registro"]
    assert not con(r["llamadas"][0], "pg_restore")


def test_una_restauracion_fallida_no_deja_huella_y_la_siguiente_vuelta_restaura(tmp_path):
    r = arrancar(tmp_path, "restauracion_falla", veces=2)
    assert r["rc"] == [1, 0] and r["listo"]
    primera, segunda = r["llamadas"]
    assert not con(primera, "COMMENT ON DATABASE")
    assert len(con(segunda, "pg_restore")) == 1
    assert len(con(segunda, "COMMENT ON DATABASE")) == 1


def test_la_clave_del_administrador_no_llega_a_ningun_fichero(tmp_path):
    r = arrancar(tmp_path, "normal")
    assert "clave-de-mentira" not in r["claves"]
    assert "clave-de-mentira" not in r["registro"]
    assert "BOE_DEMO_CLAVE_ADMIN" not in r["claves"]
    assert "BOE_DEMO_BASE=base-prueba.x" in r["claves"]
```

In `test_correrlo_otra_vez_no_baja_ni_clona_lo_que_ya_tiene`, add `assert not con(segunda, "pg_restore")`.

- [ ] **Step 3: Run them and watch them fail.**

Run: `uv run --directory despliegue/aws pytest tests/test_arranque.py tests/test_arranque_en_ubuntu.py -q`
Expected: FAIL (the template still restores through the container and writes `BOE_DEMO_CLAVE_ADMIN`).

- [ ] **Step 4: Implement the template.** In `despliegue/aws/arranque.sh.plantilla`:

Change the header comment's first line to `# El primer arranque de la demo en AWS (diseños 2026-10-13-demo-aws §4 y 2026-10-29-demo-aws-rds §4).`

In `reintentar`, send the failure line to stderr: `echo "falló ($intento/5): $*" >&2`, and add to its comment: `Por qué a stderr: así un $(reintentar …) sólo recoge la salida de la orden; el registro recibe las dos.`

After `CLAVES="$RAIZ/claves.env"` add:

```bash
VOLCADO="$REPO/despliegue/datos/boe_demo.dump"
CA_RDS="$RAIZ/rds-ca.pem"
```

Make the install condition and line include the PostgreSQL client:

```bash
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1 \
    || ! command -v git >/dev/null || ! command -v psql >/dev/null; then
  reintentar apt-get update -q
  reintentar apt-get -o DPkg::Lock::Timeout=600 install -y -q docker.io docker-compose-v2 git \
    postgresql-client-16
fi
```

Replace the dump download's target with `"$VOLCADO"` in both lines that name `"$REPO/despliegue/datos/boe_demo.dump"`.

Replace the `claves.env` block with:

```bash
# Las claves de la web nacen aquí y no salen de la instancia: ni Pulumi ni user_data las
# ven. La del administrador no está: vive en el secreto que gestiona RDS.
if [ ! -f "$CLAVES" ]; then
  (
    umask 077
    {
      echo "BOE_DEMO_CLAVE_PAGINAS=$(openssl rand -hex 24)"
      echo "BOE_DEMO_CLAVE_CHAT=$(openssl rand -hex 24)"
      echo "BOE_DEMO_MODELO=$MODELO"
      echo "BOE_DEMO_BASE=$BASE"
    } >"$CLAVES"
  )
fi

# La base en RDS (diseño 2026-10-29-demo-aws-rds §4). psql y pg_restore leen de estas
# variables a quién hablan y cómo: TLS comprobando el certificado con la autoridad de RDS.
if [ ! -s "$CA_RDS" ]; then
  reintentar curl -fsS -o "$CA_RDS" \
    "https://truststore.pki.rds.amazonaws.com/$REGION/$REGION-bundle.pem"
fi
export PGHOST="$BASE" PGPORT=5432 PGUSER=boe PGSSLMODE=verify-full PGSSLROOTCERT="$CA_RDS"
# La clave del administrador va sólo al entorno de este script: ningún fichero la guarda.
SECRETO_JSON=$(reintentar aws secretsmanager get-secret-value --region "$REGION" \
  --secret-id "$SECRETO" --query SecretString --output text)
export PGPASSWORD
PGPASSWORD=$(printf '%s' "$SECRETO_JSON" \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["password"])')
unset SECRETO_JSON

# Por qué un bucle y no sólo `aws rds wait`: el waiter no arranca una base parada, y una que
# se está parando hay que dejarla parar antes de arrancarla. 60 vueltas de 30 s: 30 min.
base_disponible() {
  local estado vuelta
  for vuelta in $(seq 1 60); do
    estado=$(aws rds describe-db-instances --region "$REGION" --db-instance-identifier "$ID_BASE" \
      --query 'DBInstances[0].DBInstanceStatus' --output text) || estado="sin respuesta"
    case "$estado" in
      available) return 0 ;;
      stopped)
        aws rds start-db-instance --region "$REGION" --db-instance-identifier "$ID_BASE" \
          >/dev/null || true ;;
    esac
    echo "la base está en '$estado' ($vuelta/60)"
    sleep 30
  done
  return 1
}
if ! base_disponible; then
  echo "la base no quedó disponible en 30 min"
  exit 1
fi

# La copia sólo se restaura si no es la que ya tiene la base: su huella va en un comentario
# de la base `boe`, que se escribe al final, cuando todo lo de antes salió bien. Una
# restauración a medias no deja huella, y la vuelta siguiente empieza de cero.
HUELLA="boe-demo volcado sha256 $(sha256sum "$VOLCADO" | cut -d' ' -f1)"
GUARDADA=$(psql -d postgres -v ON_ERROR_STOP=1 -Atc \
  "SELECT coalesce(shobj_description(oid, 'pg_database'), '') FROM pg_database WHERE datname = 'boe'")
RESTAURADA=""
if [ "$GUARDADA" != "$HUELLA" ]; then
  echo "== $(date -u +%FT%TZ) restaurando la copia en la base"
  psql -d postgres -v ON_ERROR_STOP=1 \
    -c 'DROP DATABASE IF EXISTS boe WITH (FORCE)' -c 'CREATE DATABASE boe'
  pg_restore --exit-on-error -d boe "$VOLCADO"
  # pg_restore no deja estadísticas: sin ANALYZE la cobertura tarda 26,9 s en vez de 7,0 s
  # (despliegue/initdb/10-restaurar.sh).
  psql -d boe -v ON_ERROR_STOP=1 -c ANALYZE
  RESTAURADA=1
fi
# Los roles y sus claves, en cada instancia nueva: claves.env es de esta instancia.
(
  set -a
  # shellcheck source=/dev/null
  . "$CLAVES"
  set +a
  POSTGRES_USER=boe POSTGRES_DB=boe bash "$REPO/despliegue/roles_demo.sh"
)
# Qué guarda quedó: en RDS los REVOKE de pg_catalog sólo avisan, y las veta guarda.comprobar.
psql -d boe -v ON_ERROR_STOP=1 -At -F ' de ' -c "
  SELECT count(*) FILTER (WHERE has_function_privilege('public', oid, 'EXECUTE')), count(*)
  FROM pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace
    AND (proname IN ('set_config', 'pg_terminate_backend', 'pg_cancel_backend',
                     'pg_logical_emit_message')
         OR proname LIKE '%\_to\_xml' OR proname LIKE '%\_to\_xmlschema'
         OR proname LIKE '%\_to\_xml\_and\_xmlschema'
         OR proname LIKE 'pg\_advisory%' OR proname LIKE 'pg\_try\_advisory%')" \
  | sed 's/^/funciones de pg_catalog que PUBLIC aún ejecuta: /'
if [ -n "$RESTAURADA" ]; then
  psql -d postgres -v ON_ERROR_STOP=1 -c "COMMENT ON DATABASE boe IS '$HUELLA'"
fi
```

In the compose part, replace the comment and line `"${C[@]}" up -d --wait --wait-timeout 900 db ollama` with:

```bash
# Por qué `up --wait` sin reintentar: si ollama no queda sana en 15 min, otro intento
# esperaría otros 15. Correr el arranque otra vez (LEEME, «Si el primer arranque se para»)
# lo cubre. `db` no arranca aquí: la base es la de RDS.
"${C[@]}" up -d --wait --wait-timeout 900 ollama
```

and `"${C[@]}" up -d web` with:

```bash
# --no-deps: el fichero base hace a web depender de db, que en AWS no existe.
"${C[@]}" up -d --no-deps web
```

- [ ] **Step 5: Run the boot tests.**

Run: `uv run --directory despliegue/aws pytest tests/test_arranque.py tests/test_arranque_en_ubuntu.py -q`
Expected: PASS, with the Ubuntu tests run (not skipped).

- [ ] **Step 6: Run the whole AWS suite and commit.**

Run: `uv run --directory despliegue/aws pytest -q`
Expected: PASS.

```bash
git add despliegue/aws/arranque.sh.plantilla despliegue/aws/tests/test_arranque.py despliegue/aws/tests/test_arranque_en_ubuntu.py
git commit -m "El primer arranque usa la base de RDS: la arranca, restaura sólo si cambió la copia y pone los roles"
```

- [ ] **Step 7: Prove the order and the hash bite, by hand.** For each edit, `uv run --directory despliegue/aws pytest tests/test_arranque_en_ubuntu.py -q` must fail, then `git checkout despliegue/aws/arranque.sh.plantilla`:
  - move the `if [ -n "$RESTAURADA" ]` block that writes `COMMENT ON DATABASE` above the `pg_restore` line: `test_una_restauracion_fallida…` fails;
  - replace `if [ "$GUARDADA" != "$HUELLA" ]; then` with `if true; then`: `test_con_la_misma_copia…` fails.

---

### Task 6: compose on AWS talks to RDS

**Files:**
- Modify: `despliegue/compose.aws.yml`
- Modify: `despliegue/aws/tests/test_compose.py`

**Interfaces:**
- Consumes: `BOE_DEMO_BASE`, `BOE_DEMO_CLAVE_PAGINAS`, `BOE_DEMO_CLAVE_CHAT` from `claves.env`, and `/opt/boe-demo/rds-ca.pem` (Task 5).

- [ ] **Step 1: Write the failing tests.** In `despliegue/aws/tests/test_compose.py`, write `BOE_DEMO_BASE` and the keys into the env file of the `servicios` fixture:

```python
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\nBOE_DEMO_BASE=base.prueba\n"
                       "BOE_DEMO_CLAVE_PAGINAS=cp\nBOE_DEMO_CLAVE_CHAT=cc\n")
```

Replace `test_los_tres_se_reinician_solos`, `test_los_limites_de_memoria_caben_en_7_gib` and `test_la_web_habla_con_el_ollama_de_la_instancia_y_lo_espera`, delete `test_la_base_tiene_15_min_para_restaurar_la_copia`, and add the RDS test:

```python
def test_ollama_y_web_se_reinician_solos(servicios):
    # `db` sigue en el fichero base para el Mac; en AWS no arranca (el arranque usa --no-deps).
    assert {n: servicios[n].get("restart") for n in ("ollama", "web")} == {
        "ollama": "unless-stopped", "web": "unless-stopped"}


def test_lo_que_corre_en_aws_cabe_en_7_gib(servicios):
    limites = {n: int(servicios[n]["mem_limit"]) for n in ("ollama", "web")}
    assert limites == {"ollama": 4 * GIB, "web": 1 * GIB}
    assert sum(limites.values()) <= 7 * GIB


def test_la_web_habla_con_el_ollama_de_la_instancia_y_lo_espera(servicios):
    web = servicios["web"]
    assert web["environment"]["BOE_DEMO_MODELO_URL"] == "http://ollama:11434"
    assert web["environment"]["BOE_DEMO_MODELO"] == infra.MODELO
    assert web["depends_on"]["ollama"]["condition"] == "service_healthy"


def test_la_web_habla_con_rds_por_tls_comprobando_el_certificado(servicios):
    web = servicios["web"]
    tls = "sslmode=verify-full&sslrootcert=/certificados/rds-ca.pem"
    assert web["environment"]["BOE_DEMO_DSN_PAGINAS"] == (
        f"postgresql://boe_demo_paginas:cp@base.prueba:5432/boe?{tls}")
    assert web["environment"]["BOE_DEMO_DSN_CHAT"] == (
        f"postgresql://boe_demo_chat:cc@base.prueba:5432/boe?{tls}")
    assert [(v["type"], v["source"], v["target"], v.get("read_only")) for v in web["volumes"]] == [
        ("bind", "/opt/boe-demo/rds-ca.pem", "/certificados/rds-ca.pem", True)]
```

- [ ] **Step 2: Run them and watch them fail.**

Run: `uv run --directory despliegue/aws pytest tests/test_compose.py -q`
Expected: FAIL on the DSNs and the volume.

- [ ] **Step 3: Rewrite `despliegue/compose.aws.yml`.**

```yaml
# La demo en AWS (diseños 2026-10-13-demo-aws §4 y 2026-10-29-demo-aws-rds §4): se aplica
# encima de docker-compose.demo.yml con `-f docker-compose.demo.yml -f compose.aws.yml`.
# Añade el Ollama de la instancia, que en el Mac es el de la máquina, las reglas de
# reinicio y la base en RDS: el servicio `db` del fichero base no arranca aquí (el arranque
# levanta `web` con --no-deps), y la web habla con RDS por TLS, comprobando el certificado
# con la autoridad de RDS que el arranque descarga. Ningún puerto sale de 127.0.0.1: la
# instancia no tiene ninguna entrada y se llega por un túnel de SSM.
services:
  ollama:
    # La versión medida en el Mac (2026-10-06-demo-latencia.md).
    image: ollama/ollama:0.35.1
    volumes:
      - ollama_modelos:/root/.ollama
    mem_limit: 4g
    healthcheck:
      test: ["CMD", "ollama", "list"]
      interval: 10s
      timeout: 5s
      retries: 30
    restart: unless-stopped
  web:
    environment:
      BOE_DEMO_MODELO_URL: http://ollama:11434
      # La dirección y las dos claves vienen de claves.env (el arranque). verify-full: el
      # certificado tiene que ser el de esa base y estar firmado por la autoridad de RDS.
      BOE_DEMO_DSN_PAGINAS: postgresql://boe_demo_paginas:${BOE_DEMO_CLAVE_PAGINAS}@${BOE_DEMO_BASE}:5432/boe?sslmode=verify-full&sslrootcert=/certificados/rds-ca.pem
      BOE_DEMO_DSN_CHAT: postgresql://boe_demo_chat:${BOE_DEMO_CLAVE_CHAT}@${BOE_DEMO_BASE}:5432/boe?sslmode=verify-full&sslrootcert=/certificados/rds-ca.pem
    volumes:
      - /opt/boe-demo/rds-ca.pem:/certificados/rds-ca.pem:ro
    depends_on:
      ollama:
        condition: service_healthy
    # Si web arranca antes de que ollama o la base contesten, sale con 2 y Docker la vuelve
    # a lanzar.
    mem_limit: 1g
    restart: unless-stopped

volumes:
  ollama_modelos:
```

- [ ] **Step 4: Run the AWS suite and the root guard over the compose files.**

Run: `uv run --directory despliegue/aws pytest -q` then `uv run pytest tests/guardas -q`
Expected: PASS.

- [ ] **Step 5: Commit.**

```bash
git add despliegue/compose.aws.yml despliegue/aws/tests/test_compose.py
git commit -m "En AWS la web habla con RDS por TLS y db no arranca"
```

---

### Task 7: `demo.sh` starts and stops the database

**Files:**
- Modify: `despliegue/aws/demo.sh`
- Modify: `despliegue/aws/tests/test_scripts.py`

**Interfaces:**
- Consumes: the stack output `idBase` (Task 3).

- [ ] **Step 1: Extend the fakes.** In `test_scripts.py`'s `nube` fixture, make the `pulumi` stub answer `idBase`:

```python
    orden(stubs, "pulumi", 'case "${@: -1}" in idInstancia) echo i-0prueba ;;'
                           ' idBase) echo base-prueba ;; region) echo eu-west-1 ;; esac\n')
```

and add to the `aws` stub's `case "$*" in`, before `*send-command*)`:

```
  *describe-db-instances*)
    e=$(cat "$LLAMADAS.base" 2>/dev/null || echo "$BASE_ESTADO"); echo "$e"
    case "$e" in starting) echo available >"$LLAMADAS.base" ;;
                 stopping) echo stopped >"$LLAMADAS.base" ;; esac ;;
  *start-db-instance*) echo starting >"$LLAMADAS.base" ;;
  *stop-db-instance*) echo stopping >"$LLAMADAS.base" ;;
```

Give `demo` a `base` parameter: `def demo(*argumentos, ssm="bien", base="available"):` and add `"BASE_ESTADO": base` to `entorno`.

- [ ] **Step 2: Write the failing tests.** Update the expected list in `test_demo_lee_las_salidas_del_stack_demo_y_no_del_seleccionado` to:

```python
        "pulumi stack output --stack demo idInstancia", "pulumi stack output --stack demo region",
        "pulumi stack output --stack demo idBase"]
```

and add:

```python
def aws_(nube) -> list[str]:
    return [linea for linea in nube.llamadas.read_text().splitlines() if linea.startswith("aws ")]


def test_encender_arranca_la_base_parada_antes_que_la_instancia(nube):
    r = nube("encender", base="stopped")
    assert r.returncode == 0, r.stderr
    assert "lista" in r.stdout
    llamadas = aws_(nube)
    base = next(i for i, l in enumerate(llamadas) if "start-db-instance" in l)
    instancia = next(i for i, l in enumerate(llamadas) if "start-instances" in l)
    assert base < instancia


def test_encender_con_la_base_disponible_no_la_arranca(nube):
    r = nube("encender", base="available")
    assert r.returncode == 0, r.stderr
    assert not [l for l in aws_(nube) if "start-db-instance" in l]


def test_encender_deja_parar_la_base_que_se_esta_parando_y_luego_la_arranca(nube):
    r = nube("encender", base="stopping")
    assert r.returncode == 0, r.stderr
    assert len([l for l in aws_(nube) if "start-db-instance" in l]) == 1


def test_apagar_para_la_instancia_y_despues_la_base(nube):
    r = nube("apagar", base="available")
    assert r.returncode == 0, r.stderr
    llamadas = aws_(nube)
    instancia = next(i for i, l in enumerate(llamadas) if "stop-instances" in l)
    base = next(i for i, l in enumerate(llamadas) if "stop-db-instance" in l)
    assert instancia < base


def test_apagar_no_toca_una_base_que_no_esta_disponible(nube):
    r = nube("apagar", base="starting")
    assert r.returncode == 0, r.stderr
    assert not [l for l in aws_(nube) if "stop-db-instance" in l]
    assert "la base está en 'starting': no la paro" in r.stdout


def test_estado_dice_el_de_la_base(nube):
    r = nube("estado", base="stopped")
    assert r.returncode == 0, r.stderr
    assert "base base-prueba: stopped" in r.stdout
```

- [ ] **Step 3: Run them and watch them fail.**

Run: `uv run --directory despliegue/aws pytest tests/test_scripts.py -q`
Expected: FAIL (no `idBase` call, no RDS calls).

- [ ] **Step 4: Implement in `demo.sh`.** Update the header lines:

```bash
#   encender          arranca la base y la instancia y espera a que la web conteste (20 min)
#   apagar            para la instancia y después la base: sólo se pagan los discos
#   estado            si están en marcha y si su primer arranque terminó
```

After `REGION=$(…)` add `BASE=$(pulumi stack output --stack demo idBase)`. After `aws_() { … }` add:

```bash
estado_base() {
  aws_ rds describe-db-instances --db-instance-identifier "$BASE" \
    --query 'DBInstances[0].DBInstanceStatus' --output text
}

# Deja la base disponible (diseño 2026-10-29-demo-aws-rds §5): una parada se arranca, y una
# que se está parando se deja parar antes. 60 vueltas de 30 s: 30 min.
base_en_marcha() {
  local estado
  for _ in $(seq 1 60); do
    estado=$(estado_base)
    case "$estado" in
      available) return 0 ;;
      stopped) aws_ rds start-db-instance --db-instance-identifier "$BASE" >/dev/null ;;
    esac
    sleep 30
  done
  echo "la base no quedó disponible en 30 min: demo.sh estado" >&2
  return 1
}
```

In `encender)`, before `aws_ ec2 start-instances`, add:

```bash
    # La base primero: arrancar las dos a la vez acorta la espera, y una web que llegue
    # antes que la base sale con 2 y Docker la vuelve a lanzar.
    if [ "$(estado_base)" = stopped ]; then
      aws_ rds start-db-instance --db-instance-identifier "$BASE" >/dev/null
    fi
```

and after `aws_ ec2 wait instance-running --instance-ids "$ID"`:

```bash
    echo "en marcha; esperando a la base"
    base_en_marcha
```

Replace the `apagar)` branch with:

```bash
  apagar)
    aws_ ec2 stop-instances --instance-ids "$ID" >/dev/null
    aws_ ec2 wait instance-stopped --instance-ids "$ID"
    echo "instancia parada"
    ESTADO_BASE=$(estado_base)
    if [ "$ESTADO_BASE" = available ]; then
      aws_ rds stop-db-instance --db-instance-identifier "$BASE" >/dev/null
      echo "base parándose: sólo se pagan los discos"
    else
      echo "la base está en '$ESTADO_BASE': no la paro (demo.sh estado)"
    fi
    ;;
```

In `estado)`, after `echo "instancia $ID: $ESTADO"` add `echo "base $BASE: $(estado_base)"`.

- [ ] **Step 5: Run the AWS suite.**

Run: `uv run --directory despliegue/aws pytest -q`
Expected: PASS.

- [ ] **Step 6: Commit.**

```bash
git add despliegue/aws/demo.sh despliegue/aws/tests/test_scripts.py
git commit -m "demo.sh enciende y apaga la base con la instancia"
```

---

### Task 8: the docs

**Files:**
- Modify: `despliegue/aws/LEEME.md`
- Modify: `docs/superpowers/specs/hechos-medidos.md`, `docs/superpowers/specs/estado-actual.md`, `docs/superpowers/specs/pendientes.md`, `PROGRESS.md`

The LEEME follows the owner's rule: steps, commands and warnings that avoid losing money, data or secrets; no notes about oddities. Every new number is copied from the spec.

- [ ] **Step 1: LEEME, the stack settings.** In the `pulumi config set` block, change the budget line to `pulumi config set limiteMensualUsd 12       # 10 si no se pone` and add `pulumi config set zona eu-west-1a           # la de la base y la instancia; eu-west-1a si no se pone`. Replace the paragraph that starts `Con 5 USD, un mes con la instancia apagada no avisa` with:

```markdown
   Con 12 USD, un mes con todo parado no avisa: el disco de la instancia cuesta unos
   2,40 USD y la base dormida unos 2,97, 5,37 en total, y el primer aviso salta a los 6. El
   presupuesto cuenta el gasto antes de los créditos, así que avisa aunque los créditos lo
   paguen todo; el plan gratuito no cobra a la tarjeta, y cuando se acaban los créditos la
   cuenta se para hasta pasar al de pago.
```

- [ ] **Step 2: LEEME, a section «La base».** After the section that explains `encender` and `apagar`, add:

````markdown
## La base

La copia vive en RDS (`db.t4g.micro`), no en la instancia, y duerme con la demo: `encender`
la arranca y `apagar` la para. AWS arranca una base que lleva 7 días parada; la vigía la vuelve
a parar si la instancia no está en marcha.

- Un commit sólo reemplaza la instancia: `pulumi up` funciona con la base parada. Un cambio en
  la base misma necesita `demo.sh encender` antes de `pulumi up`.
- Una copia nueva (otro `boe_demo.dump`) se restaura sola en el primer arranque de la instancia
  siguiente. La misma copia no se vuelve a restaurar.
- Antes de que acabe el plan gratuito, `pulumi destroy` se lleva la base sin instantánea final:
  la copia está en el bucket.

Para probar la vigía sin esperar 7 días, con la instancia parada y la base disponible:

```bash
aws stepfunctions start-execution --profile boe-demo --region eu-west-1 \
  --state-machine-arn "$(cd despliegue/aws && pulumi stack output --stack demo maquinaVigia)"
```

A los pocos minutos la base pasa a `stopping` (`demo.sh estado`). Con la instancia en marcha,
la ejecución termina en `Dejarla` y la base sigue disponible.
````

- [ ] **Step 3: LEEME, the first-deploy checks.** In the section on measuring before demoing, add the six checks of spec §8 as numbered steps, each with its command. Check 2 is, on the instance (through `demo.sh`'s SSM or a session):

```bash
. /opt/boe-demo/claves.env && psql "postgresql://boe_demo_chat:$BOE_DEMO_CLAVE_CHAT@$BOE_DEMO_BASE/boe?sslmode=verify-full&sslrootcert=/opt/boe-demo/rds-ca.pem" -c "SELECT set_config('temp_file_limit', '1GB', true)"
```

and must answer `permission denied to set parameter "temp_file_limit"`. Check 1 reads the restore time and the `funciones de pg_catalog que PUBLIC aún ejecuta` line from `demo.sh registro`. Checks 3 to 6 follow §8 word for word, with the commands the LEEME already uses for measuring (`evaluar_preguntas` on `desarrollo`) and the `aws stepfunctions start-execution` above. The results go to `docs/superpowers/specs/2026-10-29-demo-aws-rds/medicion-primer-despliegue.txt`, which the owner's run creates.

- [ ] **Step 4: `hechos-medidos.md`.** Add a section `## RDS sin superusuario (2026-10-29)` with the spec's §1.3 table and its five bullets (the numbers exactly as in the spec: 40 signatures under 29 names, 10.0 s, 41,128 kB, 192,055 kB, about 46 MB in 0.5 s, `max_connections` 79, `shared_buffers` 230,818 kB), pointing to `docs/superpowers/specs/2026-10-29-demo-aws-rds/` for the outputs.

- [ ] **Step 5: `estado-actual.md` and `pendientes.md`.** In *Now*, under the AWS demo, add one sentence: the database moves to RDS on branch `aws-rds` (this unit), built and not deployed. In `pendientes.md`, add an owner block for this unit: the first deploy with spec §8's six checks; the speed decision if page reads pass 30 s on `db.t4g.micro` (fallback: Postgres in Docker); watching the RDS-managed secret's rotation while the database is stopped.

- [ ] **Step 6: `PROGRESS.md`.** Add the newest section at the top of the numbered list (after §1–§13b, newest first): take the next number with `/usr/bin/grep -oE '^## [0-9]+' PROGRESS.md | sort -k2 -n | tail -1`, and write what was built, the test counts from Task 9, and what waits on the owner.

- [ ] **Step 7: Check the prose.**

Run: `python3 /Users/autobot/.claude/hooks/humanizer_check.py file despliegue/aws/LEEME.md` and the same for each changed doc (an absolute path: the worktree sandbox refuses a computed one such as `$HOME`).
Expected: exit 0 for each.

- [ ] **Step 8: Commit.**

```bash
git add despliegue/aws/LEEME.md docs/superpowers/specs/hechos-medidos.md docs/superpowers/specs/estado-actual.md docs/superpowers/specs/pendientes.md PROGRESS.md
git commit -m "Docs de la unidad aws-rds: LEEME, hechos medidos, estado actual, pendientes y PROGRESS"
```

---

### Task 9: the finish line

- [ ] **Step 1: The full root suite, lint and types.**

Run: `uv run pytest -n auto` then `uv run ruff check` then `uv run mypy`
Expected: PASS, `db` tests run. Write the passed count into the PROGRESS section.

- [ ] **Step 2: The AWS suite.**

Run: `uv run --directory despliegue/aws pytest -q`
Expected: PASS with nothing skipped. Write the count into the PROGRESS section.

- [ ] **Step 3: The entry-point count is unchanged.**

Run: `/usr/bin/grep -rn 'if __name__ == "__main__"' src/ | wc -l`
Expected: `22`.

- [ ] **Step 4: Review.** Use superpowers:requesting-code-review on the branch against `main`, with the spec as the requirement. Fix what it finds, rerun Steps 1 and 2, amend the PROGRESS counts, and commit the fixes.

- [ ] **Step 5: Stop for the owner.** Merging into `main`, pushing, and the first deploy (spec §8) are the owner's decisions. Report the branch, the counts and the six checks waiting.
