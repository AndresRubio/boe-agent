# Unit T2: the scheduled pipeline on the Mac, design, 2026-11-12

T2 builds one new command that runs the whole runbook of `carga-de-meses.md` on its own against
5433, plus what the Mac needs around it: a backup before each run, the copy on 5434 and
`boe_demo.dump` rebuilt after a run that passes its checks, a container image, and a launchd job
that starts it at 09:00, on wake and at login. It adds migration `0042`, the runs table. The
owner applies `0042` on 5433, creates the pipeline's database role, installs the launchd job, and
starts and watches the first run.

The owner settled the pipeline's shape on 2026-11-11
([overall design](2026-11-11-tuberia-programada-design.md), §2 to §4, §6, §7, §9, §10), and T1
built the library parts it calls ([T1 design](2026-11-11-unidad-t1-endurecimiento-design.md),
merged as pull requests 2 and 4). This document says what T2 adds, module by module. The owner
answered its six questions on 2026-11-13 and accepted every proposal (§9): T2 is built as T2a,
T2b and T2c, in that order.

Zero live requests were spent on it. Everything measured is code read by line at `2fd551e`,
read-only SQL on 5433 on 2026-11-12 and 2026-11-13, throwaway containers with no access to 5433
and one `pg_isready` against 5434 on 2026-11-13, and `man launchd.plist` on this Mac.

## 1. What exists, measured

### 1.1 What T1 left for T2

| T1 section | What waits for T2 |
|---|---|
| §2.1 | Build each source's `Cliente` with `tope=TOPE_POR_FUENTE[fuente]` (`comandos/cola.py:109`, 1,000 each), one client per source per run, and write its `parada` into the runs table |
| §2.3 | Call `reabrir_temporales` (`comandos/cola.py:307`) once a week and list the `dead_letter` days that stay |
| §2.4 | `except ParadaDura` around each step: that source stops and nothing is published |
| §2.6 | Compute each window from the database and end it at `ayer_en_madrid()` (`dominio/calendario.py:102`) |
| §2.7 | Refuse to start unless `migraciones.estado` (`db/migraciones.py:159`) returns three empty tuples, and ship `migraciones/` in the image |
| §2.8 | Take the lock with `cerrojo.tomar` (`db/cerrojo.py:26`) on the pipeline's own connection and check `estado` instead of calling `aplicar` |
| §2.10 | `desde` for `ventanas_tocadas` (T1 says the start of the last run whose projection finished; DT2-5 moves it to that projection's own cutoff), the loop over touched days one day per call, the days earlier runs failed to project, and the report of new quarantine causes |
| §2.12 | List `organismos_q_sin_clasificar` (`db/entidades.py:1064`) in the report |
| §8 | Say when the same `(fuente, ventana)` stopped the last N runs; decide what to do with an `en_curso` row whose holder died while nobody else can hold the lock |

`pendientes.md` (§5, the T1 paragraph) adds two notes for T2's report: `cola procesar` records
an unexpected exception as its class and message with no traceback, and a fault that hits every
day charges one attempt to each claimable day in a single pass, so the report should say when
several days of one pass failed with the same class.

### 1.2 The database the pipeline will find

Read-only SQL on 5433, 2026-11-12:

- `cola_de_trabajo` holds 678 `hecho` rows per source, 2025-01-01 to 2026-11-09, with
  `max(intentos)` 0. No row is open.
- `migracion` holds 41 rows; the last is `0041_metricas_paralelas`.
- The cluster has one role outside `pg_*`: `boe`, superuser, `CREATEROLE`, `CREATEDB`.
- Database `boe` has `datacl` NULL, so PUBLIC keeps the defaults: `CONNECT` and `TEMPORARY`.
  Schema `public` has `{pg_database_owner=UC/pg_database_owner,=U/pg_database_owner}`, so PUBLIC
  may use it and may not create in it.
- Server `PostgreSQL 16.15 (Debian 16.15-1.pgdg12+2)`, database 2,306 MB.
- `l0_paginas` stores `fetched_at` with `DEFAULT now()` (`migraciones/0004_l0_paginas.sql:46`),
  and `l0_documentos` the same (`0009:49`). Both are the database's clock.

No function reads the newest queued day of a source: `db/cola.py` has `encolar`, `reclamar`,
`completar`, `fallar`, `devolver`, `sin_cerrar` and `reparto`. `src/boe_agent/datos/tipo_entidad_fuera.csv`
(the `Q` bodies left out of the curated list on purpose) is read only by
`tests/dominio/test_tipo_entidad.py`; no module in `src/` loads it.

### 1.3 What a run asks the sources for

- BDNS pages per day, `count(DISTINCT pagina)` per `ventana` over `l0_paginas` with endpoint
  `concesiones/busqueda` (2026-11-12): the 116 days with pages from 2026-07-15 to 2026-11-09 hold
  286 pages (max 52, p50 1, p90 4); the 557 days before hold 2,889 (max 220, p50 2, p90 11). Five
  days were declared empty and store no page (`conteos_dia`, `accion = 'vacia'`).
- A daily BDNS run sends one count request per day of its 120-day window, plus every page of each
  day whose count moved. If every day moved it would send about 120 + 286 = 406 requests today.
  How many days move per day is not measured: `conteos_dia` holds 43 repeated probes over 34 days,
  9 of which saw their count change (2026-11-12, the same figure the overall design §1.2 gives).
  Recent days hold few pages because BDNS keeps adding records for months (p50 34 to 54 days,
  `hechos-medidos.md`), so the 286 will grow.
- The weekly deep re-sweep back to 2025-01-01 would send at least 678 count requests, and about
  678 + 3,175 = 3,853 if every day moved, which at one request per second is a little over an hour.
- A BOE day costs its sumario plus one request per announcement: mean 45 documents per day with
  documents, max 168 (T1 design §1.2). In §95's load 14 BOE days took 486 s and 14 BDNS days 30 s.
- A BDNS response in maintenance (`ERR_MANTENIMIENTO_BBDD`) arrives after about 60 s (`AGENTS.md`)
  and the client retries it three times (T1 design §8). Over a 120-day window that is about 6 h
  of one run, and one attempt charged to every day.

### 1.4 A dump check that reads only the table of contents misses a truncated file

The overall design §3 step 3 checks each backup with `pg_restore --list`. On 2026-11-13 a
throwaway `postgres:16-alpine` (`--network none`) dumped a 600,000-row database with `pg_dump -Fc`,
once to a file and once through stdout, about 21.5 MB each. Each was cut to 99%, 90%, 50% and 10%
of its bytes. `pg_restore --list` exited 0 on all eight cut files. `pg_restore -f /dev/null`,
which reads every data block, exited 1 on all eight with `could not read from input file: end of
file`, and 0 on both whole files. So T2 checks a dump with a full read (DT2-9).

### 1.5 Grants travel inside a dump

On 2026-11-13 a second throwaway `postgres:16-alpine` (`--network none`) granted `SELECT, INSERT,
UPDATE` on a table and its sequence to a role `boe_tuberia`, plus an `ALTER DEFAULT PRIVILEGES`,
and dumped the database twice. The plain `pg_dump -Fc` held 3 `ACL` or `DEFAULT ACL` entries; the
one with `-x` (`--no-privileges`) held 0. With the role dropped, `pg_restore --exit-on-error`
of the first failed with `role "boe_tuberia" does not exist` on its `GRANT`, and the second
restored with exit 0. Every restore of the demo dump uses `--exit-on-error` without `-x`
(`despliegue/initdb/10-restaurar.sh:5`, `despliegue/aws/arranque.sh.plantilla:140`), and neither
5434 nor AWS has the role, so once the role exists on 5433 a plain demo dump would stop both.
5433 holds no explicit grant today: 0 relations and 0 functions in `public` with an ACL, 0 rows in
`pg_default_acl` (read-only SQL, 2026-11-13). A `-x` dump therefore carries what today's dumps
carry, and `roles_demo.sql` sets every grant on the copies (DT2-15).

### 1.6 The image

- `despliegue/Dockerfile` builds the web from `ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim`,
  copies `pyproject.toml`, `uv.lock` and `src`, and runs `uv sync --frozen --extra web`. Its base is
  Debian 13 (trixie) and holds no `pg_dump`, `pg_restore` or `psql` (checked 2026-11-13).
- Inside the web image built from it (`boe-demo-web:latest`, `--network none`),
  `DIRECTORIO_POR_DEFECTO` is `/app/migraciones` and the directory does not exist (2026-11-13).
  Copying `migraciones/` to `/app/migraciones` closes the gap T1 §2.7 left open.
- The AWS instance builds the same Dockerfile with `compose build web`
  (`despliegue/aws/arranque.sh.plantilla:179`).
- This Mac has no `pg_dump` either (`which`, 2026-11-13). The test containers are
  `postgres:16-alpine` (`tests/conftest.py:47`), which ships the version 16 tools.

### 1.7 The Mac

- The system time zone is `Europe/Madrid` (`/etc/localtime`).
- `man launchd.plist`: with `StartCalendarInterval`, "launchd will start the job the next time
  the computer wakes up" when it slept through the time, and several missed firings coalesce into
  one. A `LaunchAgent` with `RunAtLoad` starts when it is loaded, which is at login.
- From a container, `host.docker.internal:5434` accepts connections (`pg_isready`, no credentials,
  2026-11-13), although 5434 is published on the Mac's `127.0.0.1` only. 5433 is published on
  `0.0.0.0`. No container was pointed at 5433. *(Added 2026-11-25, PROGRESS.md §119: `docker-compose.yml`
  publishes 5433 on `127.0.0.1` too, and the container was recreated that day (`pendientes.md` O-21).
  Afterwards a container still reached 5433 through `host.docker.internal` (`pg_isready`, no credentials).)*
- Free space: 187 GiB on the Mac's data volume, 396 GB on the Docker VM disk that holds 5434's
  data (2026-11-13). `despliegue/datos/` holds `boe_demo.dump` (350,618,337 bytes) and
  `boe-5433-antes-de-2026-10-27.dump` (348,185,434 bytes).
- `boe-agent-db-1` (5433) and `boe-demo-db-1` (5434) are both `pgvector/pgvector:pg16`. The
  repository's `docker-compose.yml` sets no restart policy for 5433.

### 1.8 The demo copy on 5434

- Its first boot restores `/datos/boe_demo.dump` with `pg_restore --exit-on-error` as the admin
  `boe`, runs `ANALYZE` *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)*, then `roles_demo.sh` (`despliegue/initdb/10-restaurar.sh`, `20-roles.sh`). *(Since 2026-12-28, PROGRESS.md §136, O-28: between the restore and the vacuum it fails if a materialized view of `0048` is left unfilled.)*
- `roles_demo.sql` changes the database it runs in (`REVOKE CONNECT, TEMPORARY ... FROM PUBLIC`
  and the grants, by `current_database()`, lines 35 to 37; every `GRANT` and `REVOKE` on
  relations and functions) and the cluster (`CREATE ROLE`, `ALTER ROLE ... SET`, lines 90 to 105).
  `roles_demo.sh` adds the two passwords and the `REVOKE` on `postgres` and `template1`, which are
  cluster-wide and survive a new database. A database restored beside `boe` therefore needs
  `roles_demo.sql` run in it, and nothing else.
- The admin's password is the compose default `boe_demo_admin` unless `BOE_DEMO_CLAVE_ADMIN` set
  another at creation (`despliegue/docker-compose.demo.yml`).
- The web reads the loaded period and the closed lists once at startup (`comandos/web.py:155` to
  `:178`). After a copy is replaced under it, it shows the old period until it restarts.

### 1.9 What ends a projection, and what ends only a day

- `proyeccion.proyectar` notes an `ErrorIngesta` of one day in `ventanas_con_fallo` and
  `motivos_de_fallo` and goes on. `_NO_SE_ANOTA` rises: the two bugs (`PersonaFisicaEnL1`,
  `FilaIncoherente`, both `ParadaDura`), `TaxonomiaInstrumentosVacia` (an operation error: the
  taxonomies are missing) and `CuotaDeCuarentenaDeRangoExcedida`, which a one-day call cannot
  reach (`comandos/proyeccion.py:163` to `:184`, T1 §1.11).
- `proyeccion_boe.proyectar` rises with `PersonaFisicaEnL1` and `ParadaDelRango`. On a one-day
  call only `DiaEnteroEnCuarentena` can fire, after that day's quarantine rows are committed
  (`comandos/proyeccion_boe.py:255` to `:272`, T1 §2.10).
- The four recomputes (`proyectar_entidades`, `proyectar_convocantes`, `clasificar_rutas`,
  `proyectar_organos`) each take the connection and leave the commit to their caller. Their hard
  stops are `DimensionVacia`, `DimensionMenguada` and `DimensionIncoherente`. In §95 each one took
  "seconds" on the whole of 5433 (`PROGRESS.md` §95).
- No source code holds `DELETE FROM`, `TRUNCATE`, `ALTER TABLE` or `ANALYZE`; the one DDL is
  `CREATE TEMP TABLE IF NOT EXISTS _entidad_nombre_cabe` (`db/entidades.py:616`), with
  `ON COMMIT DROP` per its docstring (`:158`). The pipeline's writes need `SELECT`, `INSERT`,
  `UPDATE` and `TEMPORARY`, as the overall design §3 said.

## 2. What T2 builds

Each part names the fix (F1 to F10) or the rule (R1 to R8) of the overall design it serves.
§3 splits the work in three; the letters in brackets say where each part goes.

### 2.1 Migration `0042`: the runs table [T2a, R4, F6]

Three insert-only tables. Nothing updates or deletes a row.

```sql
CREATE TABLE corrida (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  maquina           text NOT NULL CHECK (maquina IN ('mac', 'aws')),
  imagen            text NOT NULL,          -- the commit the image was built from
  empezada_en       timestamptz NOT NULL,   -- the database clock at the start
  acabada_en        timestamptz NOT NULL DEFAULT now(),
  hoy               date NOT NULL,          -- the day in Madrid at the start
  semanal           boolean NOT NULL,       -- the weekly phases ran to their end
  resultado         text NOT NULL CHECK (resultado IN
                      ('al_dia', 'incompleta', 'fallida', 'parada_dura', 'rechazada')),
  copia_de_seguridad text,                  -- the backup's file name; NULL when none was taken
  avisos            text[] NOT NULL,        -- the items for the owner, as stable keys (§2.6)
  cuentas           jsonb NOT NULL,         -- counts and seconds per step, for people to read
  CHECK (acabada_en >= empezada_en)
);

CREATE TABLE corrida_fuente (
  corrida_id        bigint NOT NULL REFERENCES corrida (id),
  fuente            text NOT NULL CHECK (fuente IN ('bdns', 'boe')),
  desde             text,                   -- the claim window, ISO days; NULL when skipped
  hasta             text,
  omitida           text,                   -- why the source did not run, or NULL
  pasadas           integer NOT NULL,
  peticiones        integer NOT NULL,
  parada            text CHECK (parada IN ('bloqueo', 'tope', 'fallos_seguidos')),
  dia_parado        text,                   -- the day given back at a stop
  dias_cerrados     integer NOT NULL,
  dias_hechos       integer NOT NULL,
  dias_repaginados  integer,                -- BDNS: days whose count moved (§9 of the overall design)
  parada_dura       text,                   -- the class name, or NULL
  corte_de_proyeccion timestamptz,          -- the clock when the projection read its days; NULL if none ran
  proyeccion_terminada boolean NOT NULL,
  sin_proyectar     text[] NOT NULL,        -- days still to project, carried to the next run
  PRIMARY KEY (corrida_id, fuente)
);

CREATE TABLE publicacion (
  corrida_id        bigint NOT NULL REFERENCES corrida (id),
  destino           text NOT NULL CHECK (destino IN ('volcado', 'copia_local')),
  hecha_en          timestamptz NOT NULL DEFAULT now(),
  sha256            text NOT NULL,
  bytes             bigint NOT NULL CHECK (bytes > 0),
  PRIMARY KEY (corrida_id, destino)
);
```

Why three: the code reads back per source (a block today, the cutoff of the last finished
projection, the days still to project, the day a stop gave back) and wants typed columns with a
`CHECK`. A publication happens after the run's row is written (§2.6, step 11), because the dump
must carry the row of the run that produced it: AWS reads its data date from that row (overall
design, default 1). `cuentas` holds what only people read (seconds per step, the projections'
`resumen`, the recomputes' quotas), so its shape can grow without a migration. `maquina` and
the `CHECK` on it are there for T3, since a column added later needs a migration of its own.

Item keys hold no personal data: they name a day, a class, a quarantine `(invariante, detalle)`
for BDNS (whose `detalle` names a field) or the `invariante` alone for BOE (whose `detalle` can
carry a NIF, T1 §1.11), a buyer's or a `Q` body's organisation NIF, or a payer's levels.

*(2026-11-14, T2c: no view. The pages role gets a column grant on four columns of `corrida` in
`roles_demo.sql` instead, §12.3 DT2c-1.)* The demo roles get nothing on these tables in T2. A view for the freshness line, with only the
columns a page shows, belongs to the web part (§2.10).

### 2.2 The pipeline's role [T2a, overall design §3]

`despliegue/rol_tuberia.sql`, idempotent, run once by the database owner, like
`roles_demo.sql` and for the same reason: a role is cluster configuration, not schema, so it does
not go in `migraciones/`. It creates `boe_tuberia` (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
NOINHERIT NOBYPASSRLS`) and grants:

- `CONNECT, TEMPORARY` on the current database and `USAGE` on schema `public`;
- `SELECT, INSERT, UPDATE` on every table in `public`, minus `INSERT, UPDATE` on `migracion`;
- `SELECT, USAGE` on every sequence (`pg_dump` reads a sequence's state with `SELECT`);
- `EXECUTE` on `pg_try_advisory_lock(bigint)` and `pg_advisory_xact_lock(bigint)`, which PUBLIC
  holds on 5433 and loses on the demo copies;
- the same table and sequence rights by `ALTER DEFAULT PRIVILEGES FOR ROLE <owner>`, so a
  migration applied later by the owner reaches the role without re-running the script.

The password comes from a psql variable, as `roles_demo.sh` passes its two. Outside its own
temporary tables the role cannot create, alter or drop anything, and it cannot truncate or delete
a row, so a pipeline bug cannot apply a migration (F3) or break the append-only rule. It can
still `UPDATE` a versioned row's values; only the code stops that (§8).

The role's grants stay on 5433. The demo dump is taken with `--no-privileges`, so it restores on
5434 and in AWS, where the role does not exist (§1.5, DT2-15). A backup keeps them: restoring one
into a cluster without the role needs the role created first, or `pg_restore -x`, and the LEEME
says so. T3 creates the role on its own database when the pipeline runs there.

### 2.3 `db/corridas.py`: write a run, read the last ones [T2a, R4]

- `registrar(conn, corrida, fuentes) -> int`: one transaction, one row in `corrida` and one per
  source in `corrida_fuente`, committed; returns the `id`.
- `registrar_publicacion(conn, *, corrida_id, destino, sha256, bytes)`: one row, committed.
  It lands with T2b, the first part that publishes (§11, item 10).
- `bloqueadas_hoy(conn, *, hoy) -> set[str]`: the sources some run of `hoy` stopped at a block.
- `ultima_proyeccion_terminada(conn, *, fuente) -> datetime | None`: `corte_de_proyeccion` of the
  newest run whose projection of that source finished.
- `sin_proyectar(conn, *, fuente) -> list[str]`: the `sin_proyectar` of the newest row of that
  source. Every row carries the list forward, so the newest one is always the whole list: a source
  that did not project (skipped, or ended by a hard stop in its fill) writes the previous list
  unchanged, and one that projected writes the previous list minus the days it projected clean,
  plus its new failures and the days it did not reach. A refused run writes no `corrida_fuente`
  row.
- `avisos_anteriores(conn) -> frozenset[str]`: the `avisos` of the newest run.
- `paradas_recientes(conn, *, fuente, n) -> list[str | None]`: `dia_parado` of the source's last
  `n` rows.
- `semanal_hecha_desde(conn, *, domingo: date) -> bool`: some run with `semanal` true has
  `hoy >= domingo` (§11, item 2).

All reads are read-only and leave the transaction to the caller, as T1's readers do.

### 2.4 Changes to the queue [T2a, F5]

- `db/cola.extremos(conn, *, fuente) -> tuple[str, str] | None` (§11, item 1; this list first
  named it `ultima_ventana`): the oldest and the newest `ventana` of the source,
  whatever its state. The first new day is the next one. A day re-armed by `rebarrer` is not
  `hecho` any more, so the newest `hecho` day (the overall design's wording in §3) would move back
  after every re-sweep; the newest queued day does not.
- `comandos/cola.procesar` gains `parar_tras_fallidos: int | None = None` (§9, answer 3): after
  that many consecutive days closed `fallido` or `dead_letter`, the pass stops claiming. `Pasada`
  gains `cortada: bool`, and `limpio` is false when it is set. `cola procesar` by hand passes
  `None` and behaves as today. `corrida_fuente.parada = 'fallos_seguidos'` comes from `cortada`:
  the client's `Parada` knows only `bloqueo` and `tope` (`red/cliente.py:69-70`).
- `comandos/cola.cerrar_huerfanas(conn, *, fuente) -> tuple[str, ...]` (§9, answer 4): every `en_curso`
  row of the source is failed through `cola.fallar` with `ultimo_error` starting
  `CorridaInterrumpida:`. Only a caller holding the run lock may call it, since under the lock no
  live process can own such a row. `CorridaInterrumpida` stays out of `CAUSAS_TEMPORALES`.

### 2.5 `db/volcados.py`: dump, check, rotate, restore beside and switch [T2b, F6, F10]

`db/` is the home because T3's restore command reuses the restore and the switch. The module runs
the version 16 `pg_dump` and `pg_restore` as subprocesses, streams their output, and never puts a
password on a command line (the DSN goes through the environment of the child process).

- `volcar(dsn, destino, *, excluir=(), sin_privilegios=False) -> Volcado`: `pg_dump -Fc` (with
  `--no-privileges` when asked) into `destino.parcial`, then `comprobar`, then an atomic rename.
  Returns the path, `bytes` and `sha256`.
- `comprobar(fichero)`: `pg_restore -f /dev/null`, a full read (§1.4). Raises
  `VolcadoIlegible` on a non-zero exit.
- `rotar(directorio, *, conservar=7)`: deletes the oldest checked backups beyond seven. It runs
  only after the new one passed `comprobar`, and it never counts a `.parcial` file.
- `restaurar_al_lado(dsn_admin, volcado, *, roles: Path) -> None`: drops a leftover `boe_nueva`,
  creates it, `pg_restore --exit-on-error` into it, `ANALYZE` *(`VACUUM (ANALYZE)` since 2026-12-22, PROGRESS.md §127, CH-3.)*, and runs `roles` (the image's copy
  of `roles_demo.sql`) inside it.
- `comprobar_copia(conn_origen, conn_nueva, directorio_migraciones)`: `migraciones.estado` on
  `boe_nueva` returns three empty tuples, and a fixed list of counts matches the origin's (current
  grants, current contracts, `entidad`, `organo`, `convocante`, `cola_de_trabajo`, `corrida`,
  `migracion`). Raises `CopiaDistinta` naming the first difference. *(Since 2026-12-28, PROGRESS.md §136, O-28: before the counts, a materialized view left unfilled in `boe_nueva` raises it too.)*
- `cambiar(dsn_admin)`: takes the run lock in `boe` (try, never wait), sets
  `ALLOW_CONNECTIONS false` on `boe`, closes the lock's connection, ends the sessions still in
  `boe`, renames `boe` to `boe_vieja` and `boe_nueva` to `boe`, checks that the new `boe` answers,
  and drops `boe_vieja` (DT2-13). Each statement that needs no other database runs from `postgres`.
  On any failure before the renames, `boe_nueva` is dropped and `boe` keeps serving.

### 2.6 `comandos/tuberia.py`: the run [T2a, with T2b's steps]

The twenty-third entry point, tagged `[live, writes]` (overall design §3: the name is settled
here). It takes no arguments. It reads `BOE_AGENT_DSN` (the pipeline role on 5433, required),
`BOE_TUBERIA_IMAGEN` (the commit, set by the image), `BOE_TUBERIA_DATOS` (the directory that holds
`copias/` and `boe_demo.dump`) and `BOE_TUBERIA_DSN_COPIA` (the 5434 admin, database `postgres`).
A missing one is a refusal. It calls library functions only, never a command's `_main`, because
every writing `_main` opens through `escritura.abrir`, which applies migrations.

1. The run opens its connection with `conectar()` and takes the lock with `cerrojo.tomar` (another holder: `CorridaEnCurso`, exit 3 through
   `registro.correr`). `empezada_en` is `SELECT now()` in a transaction of its own, so it is the
   clock that writes `fetched_at`. `hoy` is `hoy_en_madrid()`, read once.
2. It refuses to start (exit 2) when `migraciones.estado` is not three empty tuples (F3), or a variable is
   missing. When the runs table exists the refusal writes its `corrida` row (`rechazada`) and no
   `corrida_fuente` row; with `0042` pending it cannot, and says so on stderr.
3. It backs up 5433 whole [T2b, F10]: `volcar` into `copias/boe-5433-<instant>.dump`, then
   `rotar`. A failure here ends the run before it writes anything but its own row: `fallida`,
   exit 1.
4. It fails the orphaned `en_curso` rows of both sources with `cerrar_huerfanas` (§9, answer 4),
   after the backup, so a run whose backup failed charges no attempt.
5. It plans each source. A source a run of `hoy` stopped at a block is skipped (`omitida`,
   F1, DT2-6). A source whose queue is empty is skipped too: the first months of a new database
   are a load by hand. Otherwise, with `ayer = hoy - 1`:
   - new days: from the day after the newest queued day (`extremos`) to `ayer`, queued with
     `encolar(..., hoy=hoy)`;
   - BDNS re-arms `[ayer - 119, ayer]` with `rebarrer` (the 120-day re-sweep) *(180 since 2026-12-21, PROGRESS.md §126, O-2.)*;
   - the claim window ends at `ayer` (F9) and starts at the earliest of: the first new day, the
     re-sweep's start for BDNS, and for BOE its oldest open day that is not `dead_letter`. BDNS
     days older than its window wait for the weekly pass (T1 §2.3).
6. It runs the weekly phases [R5, R8] when no run with `semanal` true has finished since the most recent
   Sunday 00:00 in Madrid (§9, answer 6): `reabrir_temporales` for both sources, then
   `taxonomias.cargar_todas` with a BDNS client of its own.
7. It fills L0 [F1, F2, F5]: the BDNS daily window, then BOE, then on a weekly run the BDNS deep
   re-sweep over `[oldest queued BDNS day, ayer - 120]` *(180 since 2026-12-21, PROGRESS.md §126, O-2.)*, the days the daily window does not hold.
   The deep pass re-arms that range with `rebarrer` only when the range holds no open day. When an
   earlier weekly pass left days open there (a block, the breaker, a hard stop), it resumes them
   without re-arming, so a cut-short re-sweep finishes on the next runs instead of starting over.
   `semanal` is true when the deep range ends with no `pendiente`, `fallido` or `en_curso` day.
   Each pass is
   `procesar(conn, Cliente(tope=1000), fuente=..., maximo=None, desde=..., hasta=...,
   parar_tras_fallidos=3)`. A pass repeats, with a new client, while the previous one stopped at
   its cap, closed at least one day, and its window still holds a claimable day (§9, answer 2). A
   block, the breaker or a cap that closed nothing ends the source's fill for the run; its
   projection and recompute still run over what it fetched. A `ParadaDura` ends the source (no
   projection, no recompute) and marks the run `parada_dura`.
8. It projects [F7, R1, R6]. Per source whose fill met no hard stop, it reads `corte_de_proyeccion` as
   `SELECT now()` and then the days: `ventanas_tocadas(desde=ultima_proyeccion_terminada(...) or
   empezada_en)` together with the previous row's `sin_proyectar`, in order, one
   `proyectar(conn, dia, dia)` per day (DT2-5):
   - a clean day is done;
   - a day in `ventanas_con_fallo` (BDNS `CuarentenaExcesiva`, BOE `VentanaSinDocumentos`, ...)
     or a BOE `DiaEnteroEnCuarentena` stays in `sin_proyectar` with its reason in the report;
   - any other `Exception` from that day is rolled back, recorded as `texto_del_fallo` (a
     psycopg error as class and SQLSTATE) and the day stays in `sin_proyectar`;
   - `ParadaDura` ends the source (`parada_dura`); `TaxonomiaInstrumentosVacia` ends the BDNS
     projection as a failed step. Either way the days not reached stay in `sin_proyectar`.
   `proyeccion_terminada` is true when the loop reached its last day.
9. It recomputes the dimensions [R2]. BDNS: `proyectar_entidades`, `proyectar_convocantes`, `clasificar_rutas`;
   BOE: `proyectar_organos`; each followed by `commit`. They run on every run whose source's
   projection ran (DT2-10). A `ParadaDura` is `parada_dura`; any other exception fails the step.
10. The gate [F6]: the run may publish when no step failed, no `ParadaDura` rose, and current grants
    and current contracts are not fewer than before the fill by more than the tombstones and
    withdrawals its projections reported. `resultado` is then:
    - `al_dia`: every source ran, its window holds no `pendiente`, `fallido` or `en_curso` day,
      and no day is left in `sin_proyectar`;
    - `incompleta`: the gate holds but something is left open (a block, a cap that closed
      nothing, the breaker, a day `fallido`, a day not projected, a source skipped);
    - `fallida` or `parada_dura`: the gate does not hold; nothing is published.
11. It writes the report's items (below) and its rows with `registrar`, before any publication, so the dump
    carries this run's row.
12. It publishes [T2b] when the gate held: `volcar` of 5433 without `chunk` (as
    `despliegue/LEEME.md` does) and without privileges (§1.5) into `boe_demo.dump.nuevo`; if 5434 answers, `restaurar_al_lado`,
    `comprobar_copia`, `cambiar` and `registrar_publicacion(destino='copia_local')`; then the
    rename to `boe_demo.dump` and `registrar_publicacion(destino='volcado')`. A failure keeps the
    old dump and the old copy, and turns the exit code to 1 with the reason in the report. When
    5434 does not answer at all, the dump is still published after its full read (§9, answer 5).
13. stdout ends with the report. `BOE_TUBERIA_DATOS/aviso.txt` is rewritten: empty when
    `resultado` is `al_dia` and no item is new, otherwise one short paragraph for a notification.
    Events `tuberia.paso` (per step: `paso`, `fuente`, `segundos`, counts) and `tuberia.fin`
    (`resultado`, `publicada`, `avisos_nuevos`) join the catalogue of
    `2026-10-20-registro-design.md`; neither carries an item's text. Exit 0 for `al_dia`, 1 for
    `incompleta`, `fallida` and `parada_dura`, 2 for `rechazada`, 3 for another run.

The report lists, every run:

| item | key | from | new when |
|---|---|---|---|
| an open quarantine cause (R1) | `cuarentena:<fuente>:<invariante>[:<detalle>]` | both `causas_abiertas(desde=empezada_en)` | `nueva` is true (T1 §2.10) |
| a conflicting buyer or payer (R2) | `organo_incoherente:<nif>`, `convocante_incoherente:<niveles>` | `incoherentes` of the recompute results | not in the previous run's `avisos` |
| a public body to type (R3) | `q_sin_clasificar:<nif>` | `organismos_q_sin_clasificar`, minus `tipo_entidad_fuera.csv` | not in the previous run's `avisos` |
| a dead-letter day (R5, B6) | `dead_letter:<fuente>:<ventana>` | `sin_cerrar`, after the weekly reopen | not in the previous run's `avisos` |
| a day stopped three runs in a row (T1 §8) | `parada_repetida:<fuente>:<ventana>` | `paradas_recientes(n=3)` | not in the previous run's `avisos` |
| days of one pass failed with one class (`pendientes.md`) | `fallos_en_serie:<fuente>:<clase>` | `ultimo_error` of the pass's failed days, two or more | not in the previous run's `avisos` |
| a day projection skipped (R6) | `sin_proyectar:<fuente>:<ventana>` | the run's `sin_proyectar` | not in the previous run's `avisos` |

The quarantine rows use T1's `nueva`, so a cause seen, resolved and back is not new; the others
compare with the last run. Reading `tipo_entidad_fuera.csv` moves its parsing from the test into
`dominio/tipo_entidad.py`, which the test then calls. A failed day's line repeats T1's note: the
row holds the class and message, and rerunning that day's `barrido` by hand shows the traceback.

### 2.7 The image [T2b]

`despliegue/Dockerfile` becomes three stages: `base` (the four lines of today up to
`uv sync`), `tuberia` (from `base`: the PostgreSQL apt repository, `postgresql-client-16`,
`COPY migraciones` to `/app/migraciones`, `COPY despliegue/roles_demo.sql`, `ARG COMMIT` into
`ENV BOE_TUBERIA_IMAGEN`, and `CMD` the pipeline) and `web` (from `base`, today's `EXPOSE` and
`CMD`), last, so `compose build web` and the AWS boot build the same web image as today (DT2-12).
The owner builds `--target tuberia` from a commit they pick with `git archive`, so uncommitted
edits never reach the image, and tags it `boe-tuberia:<commit>` and `boe-tuberia:fijada`. A
version 16 client matches 5433, 5434 and the tests' containers.

### 2.8 The Mac [T2b]

- `despliegue/mac/tuberia.sh` (bash, which macOS ships and CI's runners have): waits up to five
  minutes for Docker and for `boe-agent-db-1` to report `healthy` (`docker inspect`, no
  connection to 5433), then runs
  `caffeinate -is docker run --rm --name boe-tuberia --env-file ~/.config/boe-agent/tuberia.env
  -v <repo>/despliegue/datos:/datos boe-tuberia:fijada`, appending stdout and stderr to
  `~/Library/Logs/boe-agent/tuberia-<date>.log`. Afterwards it posts `aviso.txt` with `osascript`
  when the file is not empty, and a fixed text naming the exit code when the container ended
  without writing it (Docker down, a crash). The exit code 3 notice says another command held
  the lock.
- `despliegue/mac/es.boe-agent.tuberia.plist`: `StartCalendarInterval` 09:00, `RunAtLoad` true,
  `ProgramArguments` the wrapper. The repository path is a placeholder the install command fills.
- `despliegue/LEEME.md` gains *La tubería en el Mac*: the env file (mode 600, outside the
  repository), the role script on 5433, the image build, the install and uninstall commands
  (`launchctl bootstrap` and `bootout gui/$UID`), a first run with `launchctl kickstart`, and how to
  restore a backup by hand.

### 2.9 Documents

`AGENTS.md`: the dated exception (default 5: the installed launchd job is the owner's standing yes
for the pipeline's `[live, writes]` on 5433; by hand every rule stands), the command line, the
list of commands that apply no migrations, and twenty-three entry points, with
`tests/apoyo/test_puntos_de_entrada.py` taught the word. `arquitectura.md`: entry point 23 and
`db/corridas`, `db/volcados`. Decision 21 in `ingestion/09-orquestacion.md`: a dated note that
launchd and the pipeline command replaced cron (default 6). `carga-de-meses.md`: one paragraph on
when a load by hand and the schedule meet (the lock, exit 3). `pendientes.md`, `estado-actual.md`
and `PROGRESS.md` §99 at the end. This design's own commit already adds a dated note to the overall
design §3 (the full read in place of `--list`, the demo dump without privileges) and to T1 §2.10
(the projection's cutoff, DT2-5), and corrects the state pages that still said T1b waited to merge.

### 2.10 What T2 leaves

- The freshness line on `/` and `/cobertura` and the web reloading its startup data when a newer
  run appears (overall design §2). That is T2c (§9, answer 1).
- Everything in AWS: the 36-hour rule, the boot check, the restore command, the timer, SNS, the
  `demo.sh` sub-command (T3).
- The 120-day window and the weekly pass's real cost: T2 records `dias_repaginados` and
  `peticiones` per source, and two weeks of rows fix the window (overall design §9).

## 3. The split

| | T2a: the run against 5433 | T2b: the Mac around it | T2c: the web sees the runs |
|---|---|---|---|
| parts | §2.1 to §2.4, §2.6 without steps 3 and 12 | §2.5, §2.7, §2.8, steps 3 and 12 | the freshness view and line, the reload |
| nature | the queue, the projections, a migration, a role | subprocesses, two databases, shell, launchd | one page change and one view |

*(2026-11-14: T2c built no view; §12.3 DT2c-1 says why.)*
| effort | `high`: windows, carried days, the gate | `high`: the switch, rotation, the wrapper | `medium` |
| runs on its own | by hand, with the owner watching and a backup taken by hand | the first scheduled run | when T2b has replaced a copy under a running web |

T2a and T2b share `comandos/tuberia.py`: T2b adds two steps to a run T2a already tested. `0042`
goes in T2a. The `AGENTS.md` exception lands with T2b, the first part that runs unattended.

## 4. Decisions

None is irreversible except the shape of `0042`, which freezes once the owner applies it. A later
change to the runs table is a new migration.

- DT2-1. Three insert-only tables (§2.1). Irreversible once applied. Rejected: one table with
  per-source columns (`bdns_parada`, `boe_parada`...), which T3 cannot grow without a migration;
  and a `jsonb` holding what the code reads back, which no `CHECK` guards.
- DT2-2. The run's row goes in before the publication, and the publication writes its own row.
  Irreversible with `0042`. Rejected: one row after publishing, which leaves the published copy
  one run behind its own data date.
- DT2-3. The role is a script, not a migration. Reversible. Rejected: `CREATE ROLE` in `0042`,
  which would put a login role and its password into every test database and into AWS's restore.
- DT2-4. One run per start, with the weekly phases inside it on the weekly day: one backup, one
  projection, one gate, one publication, one row. Reversible. Rejected: a second run after the
  daily one, which dumps 5433 twice and rebuilds 5434 twice within minutes. T1's answer 2 asked
  for the weekly pass to claim its own window after the daily one; step 7 keeps that order.
- DT2-5. The projection reads `ventanas_tocadas` since the cutoff of the last finished projection,
  the instant that projection read its own days, plus the days the last row carried. Under the run
  lock no other process writes L0 between a run's cutoff and the end of that run, so consecutive
  cutoffs split L0's writes without overlap and each changed day is projected once. T1 §2.10 wrote
  "the start of the last run whose projection finished"; reading from a run's start would project
  every day that run fetched a second time in the next run, and write RV-3's false `corregida`
  versions twice. With no earlier run it reads since this run's start, so the first run projects
  only what it fetched: 5433 is projected up to 2026-11-09 by hand (§95). Reversible.
- DT2-6. A block stops its source for the rest of the Madrid day, and the other source runs.
  Reversible. The overall design says the run refuses to start; it also says a block "stops that
  source for the day", and BOE has nothing to do with a BDNS firewall.
- DT2-7. A source with an empty queue is skipped, not loaded from 2025-01-01. Reversible.
- DT2-8. A `fallido` day waits for the next run; a run does not sleep through a backoff.
  Reversible. Daily runs then take five days to dead-letter a day, and the weekly reopen gives
  temporary causes a new cycle.
- DT2-9. A dump is checked by reading it whole (§1.4). Reversible. It corrects the overall design's
  `--list`, which passed a file cut to 10%.
- DT2-10. The recomputes run on every run whose projection ran, even when nothing was written.
  Reversible. Rejected: skipping them when the projections wrote nothing, which leaves a dimension
  stale after a run that crashed between projecting and recomputing, since the next run re-projects
  the same days without changes.
- DT2-11. The notification text is written by Python into `aviso.txt`, and the wrapper only posts
  it. Reversible. The rules for "new" live in tested code, and the shell stays dumb.
- DT2-12. The pipeline is a build stage of the web's Dockerfile. Reversible. It is the same code
  and the same base on the Mac and in AWS, and the web image the AWS boot builds does not change
  until T3 asks for the `tuberia` target.
- DT2-13. `boe_vieja` is dropped as soon as the new `boe` answers, as in AWS (overall design §5).
  Reversible. Rejected: keeping it until the next run as a rollback, a third copy for a case the
  gate already guards.
- DT2-14. Configuration comes from four environment variables, like the web's. Reversible. No
  config file inside the repository and no flags the wrapper must keep in step.
- DT2-15. The demo dump is taken with `--no-privileges`; the backup is not (§1.5). Reversible.
  Rejected: creating `boe_tuberia` on 5434 before every restore, which would put a login role
  where nothing logs in with it, and still leave AWS's boot restore failing until T3. The copies
  lose nothing, since 5433 grants nothing explicitly today and `roles_demo.sql` sets every grant
  they need.
- DT2-16. A weekly re-sweep cut short resumes its open days on the next runs without re-arming the
  range again (§2.6, step 7). Reversible. Rejected: re-arming on every retry, which would restart
  about 560 days after each block and might never finish.

## 5. Guards, and what each refuses

| guard | refuses |
|---|---|
| `cerrojo.tomar` on the run's connection | a second writer during the run, by hand or scheduled |
| `migraciones.estado` with three empty tuples | a run on a schema the code does not expect (F3) |
| the role without DDL or `DELETE` | a pipeline bug applying a migration, deleting or truncating |
| `INSERT, UPDATE` revoked on `migracion` | a forged migration row |
| the backup before any write but a refusal's row, checked whole | a run with no way back, and a truncated backup pushing out a good one (F10) |
| `--no-privileges` on the demo dump | a published dump that names `boe_tuberia` and stops every restore where that role is missing |
| windows ending at `ayer` in Madrid | a day stored before it ends (F9) |
| `Cliente(tope=1000)` per pass, repeated only after progress | a pass draining the source; a loop of passes that close nothing (F2) |
| `bloqueadas_hoy` | a second request into a block the same day (F1) |
| `parar_tras_fallidos=3` | one outage charging an attempt to every day of a window (§9, answer 3) |
| `cerrar_huerfanas` | a day that kills the process being claimed forever without an attempt (§9, answer 4) |
| `ParadaDura` around each step | a hard stop recorded as an ordinary failure and published (R7) |
| the gate | publishing after a failed step, or after current rows fell (F6) |
| `comprobar_copia` before `cambiar` | a copy whose counts or migrations differ from 5433 replacing the demo |
| the try-lock in `cambiar` | switching a copy while a command writes it |
| the insert-only tables (no `UPDATE` or `DELETE` in `db/corridas.py`, a text guard) | rewriting what a run reported |

## 6. Tests

`db` marks the files that need Docker. The mutation column gives the text to replace; each runs
as `uv run python -m tests.apoyo.mutar FICHERO VIEJO NUEVO -- <test file> -q`. The command's
tests call the library function with a fixed `ahora`, clients on `httpx.MockTransport` or the fake
server of `tests/apoyo/servidor_concesiones.py`, and a temporary directory for `BOE_TUBERIA_DATOS`.
The dump and restore tests run the real version 16 tools inside the test's `postgres:16-alpine`
through `docker exec`, so the host needs none: the module takes the command prefix as a
parameter, empty in the image.

### T2a

| test file | `db` | behaviour | mutation |
|---|---|---|---|
| `tests/db/test_corridas.py` (new) | yes | `registrar` writes one `corrida` and one row per source in one transaction | drop the commit |
| same | yes | `bloqueadas_hoy` returns BDNS for a block today and nothing for one yesterday | `hoy = %s` to `hoy <= %s` |
| same | yes | `ultima_proyeccion_terminada` skips a newer run whose projection did not finish | drop `proyeccion_terminada` from the predicate |
| same | yes | `semanal_hecha_desde` is false before Sunday's run and true after | `>=` to `>` |
| `tests/db/test_rol_tuberia.py` (new) | yes | as `boe_tuberia`: a projection, the four recomputes and a queue pass run; `CREATE TABLE`, `DELETE` and `INSERT INTO migracion` are refused | grant `CREATE` on `public` in the script |
| `tests/db/test_cola.py` | yes | `extremos` returns the newest day although it is `pendiente` after `rebarrer` | add `AND estado = 'hecho'` |
| `tests/comandos/test_cola.py` | yes | with `parar_tras_fallidos=3`, five days that all fail: three `fallido`, two never claimed, `cortada` true | `>=` to `>` in the count |
| same | yes | `cerrar_huerfanas` turns an `en_curso` row into `fallido` with one more attempt and `CorridaInterrumpida` first | `fallar` to `devolver` |
| `tests/comandos/test_tuberia.py` (new) | yes | a pending migration refuses with exit 2 and writes nothing | drop the `estado` check |
| same | yes | windows: queue ends 2026-11-09, `ahora` 2026-11-13 08:00 Madrid: BDNS claims `[2026-07-16, 2026-11-12]` (`ayer - 119`), BOE `[2026-11-10, 2026-11-12]`, and the weekly deep range ends at 2026-07-15 | `ayer` to `hoy` |
| same | yes | a block on BDNS: BOE still runs, `corrida_fuente` says `bloqueo`, a second run the same day skips BDNS | drop the `bloqueadas_hoy` check |
| same | yes | a pass stopped at its cap after closing days repeats; one that closed none does not | the "closed at least one" condition to `True` |
| same | yes | a day L0 touched since the last finished projection is projected; an untouched one is not; a day the previous run fetched and projected is not projected again | `corte_de_proyeccion` to `empezada_en` in the reader |
| same | yes | a BDNS `CuarentenaExcesiva` day is carried to the next run and projected there | drop the carried days from the union |
| same | yes | a carried day survives a run whose BDNS source was skipped, and is projected by the run after it | write `[]` for a source that did not project |
| same | yes | `PersonaFisicaEnL0` in the fill: `parada_dura`, nothing published, exit 1 | `except ParadaDura` to `except ()` |
| same | yes | a weekly run on Sunday reopens a `ReadTimeout` dead letter and loads the taxonomies; Monday's run does neither | the Sunday computation to `hoy` |
| same | yes | a weekly pass a block cut short leaves days `pendiente`; the next run claims them and re-arms no `hecho` day of the deep range | always call `rebarrer` on the deep range |
| same | yes | a `Q` body in `tipo_entidad_fuera.csv` is not an item; another is, once | drop the file's filter |
| same | yes | a psycopg error with a marker in its message, raised while projecting one day: the marker reaches neither the report nor any event (`CODING_STANDARDS.md`) | `texto_del_fallo` to `describir` |
| `tests/guardas/test_capas.py` | no | `comandos/tuberia.py` imports neither `aplicar` nor `escritura` | add `from boe_agent.db.escritura import abrir` |
| `tests/db/test_migraciones_texto` style guard | no | `db/corridas.py` holds no `UPDATE` or `DELETE` | add an `UPDATE corrida` string |

### T2b

| test file | `db` | behaviour | mutation |
|---|---|---|---|
| `tests/db/test_volcados.py` (new) | yes | `volcar` leaves a dump that `comprobar` reads whole; a copy cut to 90% raises `VolcadoIlegible` | `-f /dev/null` to `--list` |
| same | yes | a database whose tables grant to `boe_tuberia`, dumped with `sin_privilegios=True`, restores with `--exit-on-error` into a database of a cluster without that role | drop `--no-privileges` |
| same | yes | `rotar` keeps seven, never counts `.parcial`, and does nothing when the new dump failed | `conservar` slice off by one |
| same | yes | `restaurar_al_lado`, `comprobar_copia` and `cambiar` on a second database of the test cluster: the new `boe` has the rows, the roles' grants, and `boe_vieja` is gone | skip `roles` |
| same | yes | `comprobar_copia` with one row missing raises and `boe` is untouched | compare one count fewer |
| same | yes | `cambiar` while another session holds the lock in `boe` raises and renames nothing | drop the try-lock |
| `tests/comandos/test_tuberia.py` | yes | a gate that fails keeps `boe_demo.dump` byte-identical | publish before the gate |
| same | yes | a backup that fails leaves an orphaned `en_curso` row as it was | move `cerrar_huerfanas` before the backup |
| `tests/despliegue/test_mac.py` (new) | no | the wrapper with stub `docker`, `caffeinate` and `osascript` on `PATH`: posts `aviso.txt` when it is not empty, posts the fixed text on exit 1 with no file, posts nothing on exit 0 with an empty file | invert the `-s` test |
| same | no | the plist parses with `plistlib` and holds 09:00 and `RunAtLoad` | none: a structure check |
| `tests/despliegue/test_imagen.py` (new, deselected by default as `imagen`) | no | the `tuberia` target holds `/app/migraciones` with the repository's files, `pg_dump --version` 16, and resolves `Europe/Madrid` | none: it builds the image |

## 7. What changes in a figure the demo shows

Nothing on the day T2 merges: no run happens until the owner applies `0042`, creates the role and
starts the first one. After that, 5434 and `boe_demo.dump` move with every run that passes the
gate, so every figure of the demo moves daily, which is the point. Two companions can move
because of the schedule itself:

- `dias en dead_letter` (0/678 per source today) can rise when a day fails five daily runs, and
  falls again on the weekly reopen when its cause was temporary.
- `contratos/ventanas cuya última observación es fallo` (0/678 today) shows a day a block or the
  cap stopped until a later run completes it (T1 §7).

The demo's period line reads "data up to" yesterday after a run, but the running web shows it only
after a restart until the web part lands (§2.10).

## 8. What this design cannot prove

- Anything about a live day: every test drives a mock. The first scheduled run is the owner's.
- How many days of the 120-day window move per day, and so what a daily run costs. The runs table
  counts it from the first run; the overall design §9 fixes the window after two weeks.
- How long `pg_dump` of 5433 and a restore into 5434 take inside the container. On 2026-11-13 a
  read-only `pg_dump -Fc` of 5433 through `docker exec` took 36 s for 350,648,640 bytes, and the same
  dump streamed into a full read 31 s; inside the image it is unmeasured. §95 restored 5434
  in 231 s with `ANALYZE` through Docker's initdb; the runs table's `cuentas` times both from the
  first run.
- That a `LaunchAgent` fires on wake and posts a notification on this Mac: `man launchd.plist` says
  the first, and the second depends on the owner allowing notifications for the terminal process
  launchd starts. The owner's first install shows both.
- That the role's `UPDATE` right cannot rewrite history. It can; only the code's tests stand there.
- Docker Desktop's start at login: the wrapper waits five minutes, a number nobody measured.
- The 1,000 cap per pass, carried from T1, which a moved mega-day of 220 pages fits.

## 9. The owner's answers, 2026-11-13

The owner accepted the six proposals as written. Each question stays as it was asked,
followed by what was decided.

1. Split T2 in three: T2a (the run against 5433), T2b (backups, the copy on 5434, the image, the
   launchd job), T2c (the freshness line and the web reload)? Each is one review, and T2a can run
   by hand before T2b exists. The web part was written under AWS in the overall design (§5), but
   the Mac needs it as soon as T2b replaces 5434 under a running web. Proposal: yes, in that
   order, with T2c before T3. The alternative is one unit, about twice T1b's size.
   Answer: yes. T2a, then T2b, then T2c, each with its own review.
2. When a pass stops at its cap with days still due and it closed at least one, repeat the fill
   pass inside the same run (a new client with a new cap of 1,000) instead of starting a whole new
   run? One backup, one projection, one publication and one row per start; the overall design's
   rule that a pass closing nothing never repeats stays. The weekly deep re-sweep then needs no
   number of its own: about 3,850 requests at worst today (§1.3) is four passes of 1,000. Proposal:
   yes. The alternative keeps a whole run per cap, which dumps 5433 and rebuilds 5434 each time,
   and gives the weekly pass a cap of its own, for example 5,000.
   Answer: yes. A pass repeats inside the run while it closed a day, and the weekly pass has
   no cap of its own. This replaces the weekly cap of T1's answer 2.
3. Stop a source for the rest of the run after three consecutive days end `fallido`? A BDNS
   maintenance window answers each request after about 60 s and the client retries it three times,
   so a 120-day window would hold the run about 6 h and charge an attempt to every day; three
   failed days in a row cost about 9 min and three attempts. It changes `cola procesar` (a new
   parameter the hand command leaves off). Proposal: yes, three, whatever the classes.
   Answer: yes, three, whatever the classes.
4. At the start, fail every `en_curso` row with `CorridaInterrumpida` (one attempt charged)?
   Under the run lock no live process can own one. Today such a row waits its 3-hour lease and is
   then claimed again without an attempt, so a day that kills the process (out of memory, a crash
   of Docker) would be claimed first and kill every run. Charging the attempt sends it to
   `dead_letter` after five runs, and `CorridaInterrumpida` is not a temporary cause, so the weekly
   reopen leaves it for a person. An owner's Ctrl-C on a hand `cola procesar` also costs that day
   one attempt. Proposal: yes. The alternative is to give the rows back without an attempt, which
   keeps the poison day.
   Answer: yes.
5. When 5434 does not answer at all (the demo copy is stopped), publish `boe_demo.dump` alone
   after its full read? The dump is what `pulumi up` sends to AWS, and the run's gate already held
   on 5433. Without 5434 nothing has restored the dump before it ships; AWS restores it into a
   second database and checks it before switching (T3). Proposal: yes. The alternative publishes
   nothing until 5434 is up.
   Answer: yes.
6. When the Mac misses a Sunday, run the weekly phases at the first run after it? The rule
   would be "no run has finished its weekly phases since the most recent Sunday 00:00 in Madrid",
   which runs on Sunday when the Mac is on and returns to Sunday the next week. Proposal: yes. The
   alternative skips that week.
   Answer: yes.

## 10. Who does what, and provenance

| step | who |
|---|---|
| T2a, T2b, T2c: plan, build, fresh review | Claude, in a worktree; the owner's word to merge each |
| Apply `0042` on 5433 | the owner (or Claude at their word, with `migraciones.aplicar`) |
| Create `boe_tuberia` on 5433 with its password | the owner |
| The env file, the image build from a chosen commit, installing the launchd job | the owner |
| The first scheduled run | the owner starts and watches it |

Code read at `2fd551e` in the worktree `.claude/worktrees/t2`, lines cited inline. Read-only SQL
on 5433 on 2026-11-12 (Madrid): the queue's states and ends, `migracion`, the roles, `datacl` and
`nspacl`, the server version and size, BDNS pages per day, and the repeated probes in
`conteos_dia`. On 2026-11-13: the count of explicit grants on 5433 (read-only), the truncated-dump
and the grants-in-a-dump experiments, each in its own `postgres:16-alpine` with `--network none`
(scripts kept in the session's scratchpad), `DIRECTORIO_POR_DEFECTO` inside `boe-demo-web:latest`
with `--network none`, the base image's OS and tools, `pg_isready` against 5434 from
`postgres:16-alpine`, `df` on the Mac and inside `boe-demo-db-1`, `/etc/localtime`, and
`man launchd.plist`.

A fresh agent read the first draft as a builder would and found five gaps, all fixed here after
checking each against the code: the grants a dump carries (§1.5, measured after it raised them),
a weekly pass cut short re-arming its whole range on every retry, the carried days of a source
that did not project, an off-by-one between step 5 and the window test, and the orphans being
charged before the backup.

## 11. What the T2a plan changed, 2026-11-13

The plan ([`2026-11-12-unidad-t2a.md`](../plans/2026-11-12-unidad-t2a.md)) departs from this
document in fifteen places, each written here in the same commit. None changes `0042`. Building
it added six more, items 16 to 21, written when T2a was finished, and its final review one more,
item 22.

1. `db/cola.extremos` returns the oldest and the newest queued day in one query, in place of
   `ultima_ventana`: the weekly deep range needs both.
2. `semanal_hecha_desde` takes the Sunday as a date and compares it with `hoy`. `hoy` comes from
   the `ahora` the tests inject, while `acabada_en` is the database clock, which tests cannot move.
3. The BDNS daily re-sweep starts no earlier than the queue's first day,
   `[max(ayer - 119, primera), ayer]` *(180 since 2026-12-21, PROGRESS.md §126, O-2.)*, so a queue younger than 120 days is not extended backwards
   by the schedule (DT2-7).
4. A missing variable refuses before connecting, exit 2, with no row. T2a reads `BOE_AGENT_DSN`,
   `BOE_TUBERIA_IMAGEN` and `BOE_TUBERIA_DATOS` (an existing directory); `BOE_TUBERIA_DSN_COPIA`
   comes with T2b.
5. `maquina` is the constant `mac` in T2; T3 says how a run in AWS sets it.
6. A failed weekly taxonomy load leaves `semanal` false, keeps the run from `al_dia` and reports
   `taxonomias:<Clase>`. When its client stopped at a block, BDNS counts as blocked for the run.
7. Four more item keys: `parada_dura:<fuente>:<Clase>`, `paso_fallido:<fuente>:<paso>:<Clase>`,
   `menguada:<libro>` and `taxonomias:<Clase>`, so a `fallida` run says why.
8. `avisos_anteriores` reads the newest run that was not refused.
9. `dias_repaginados` counts the BDNS days with a page stored during the run's fill, new days
   included.
10. `registrar_publicacion` lands with T2b; the `publicacion` table stays in `0042`.
11. `rol_tuberia.sql` takes no password; the owner sets it with `\password boe_tuberia`, so the
    tests run the owner's file unchanged.
12. `comandos/cola.py`'s `texto_del_fallo` and `nombre_de_la_causa` lose the `_` that started
    their names, since `comandos/tuberia.py` imports both.
13. `parada_repetida` is this run's `dia_parado` plus the previous two rows'.
14. The weekly deep pass runs only when BDNS's daily fill ended without a stop.
15. `rol_tuberia.sql` also grants `EXECUTE` on every function in `public`, and as a default privilege.
    The BOE write path calls `clave_adjudicatario` (the unique index on `contrato`) and the search
    indexes call `normalizar_busqueda`; PUBLIC holds those rights on 5433 and loses them on the demo
    copies, and T3 creates the role on its own database. The default privileges (tables, sequences,
    functions) name the owner of `migracion` with `FOR ROLE`, as §2.2 asked, so whoever runs the file
    must be that owner, a member of it or a superuser. A closing block fails the run if the role ends
    up able to create in `public`, write `migracion`, or delete or truncate a table.
16. The weekly deep pass also needs the taxonomies loaded in the same run. Otherwise a taxonomy load
    that keeps failing leaves `semanal` false, every run counts as weekly, and each one re-arms and
    re-probes the whole deep range (about 560 days today).
17. A BDNS quarantine key keeps its `detalle` only when it is a bare field token (`beneficiario`, the
    one detail on 5433 on 2026-11-13, 708 rows); any other detail goes into the key as the first 8
    hex characters of its sha256. The store's fallback writes PostgreSQL's message into `detalle`,
    other details quote source values, and the key reaches the row, stdout and `aviso.txt`.
18. The projection reads L0 since the cutoff of the last finished projection, or else since the start
    of the oldest run in the table (`corridas.primera_empezada_en`, refused runs included), or else
    since this run's start. Without the middle step, days a first run fetched and then lost to a hard
    stop would never be projected. Reading from an old refused run only projects more days, which costs
    time. A first run that dies before writing its row (killed, or an exception escaping before
    `registrar`) leaves `corrida` empty, so the next run reads L0 only from its own start and never
    projects the days the dead run fetched; the code leaves that case to the owner, who watches the
    first run, and `despliegue/LEEME.md` (*La tubería a mano*) says to project those days by hand.
19. A failure in a step that writes outside a fill pass (`huerfanas`, `plan`, `reapertura`, the deep
    pass's re-arm) is a failed step, `paso_fallido:<fuente>:<paso>:<Clase>`, and the run is recorded
    `fallida`. An exception that still escapes (a read between steps, `registrar` itself) leaves a
    short text in `aviso.txt`, so the wrapper never posts the previous run's notice, and exits 1.
20. The items live in `comandos/avisos_de_corrida.py`, the run's projection and recompute in
    `comandos/proyeccion_de_corrida.py`, and what the run knows of each source (its book, projector,
    L0 store, recomputes, closed-rows field and incoherent prefix) in one frozen record per source in
    `comandos/fuentes_de_corrida.py`: three helpers without `__main__`, which keep
    `comandos/tuberia.py` near 900 lines. `organo_incoherente` and `convocante_incoherente` are carried
    from the previous run, not new, when this run's recompute did not run, and `fallos_en_serie` cuts a
    psycopg class at its ` (sqlstate` suffix.
    2026-11-13, T2b: it added `comandos/lecturas_de_corrida.py` and `comandos/copias_de_corrida.py`, so
    there are five helpers without `__main__`, and `comandos/tuberia.py` is 1,241 lines
    by `wc -l`.
21. The weekly taxonomy load is skipped when BDNS was blocked earlier the same day (DT2-6), and a
    failed taxonomy load makes the run `incompleta`, not `fallida`: the data the run touched is
    consistent and the next run tries again.
22. A source's dimensions are recomputed only after a projection that reached its last day
    (`proyeccion_terminada`), so not after a `TaxonomiaInstrumentosVacia` or a hard stop. Nothing is
    lost: that run is `fallida` or `parada_dura`, the days it did not reach stay in `sin_proyectar`, and
    the next run projects them and recomputes.

### What the T2b plan changed, 2026-11-13

The T2b plan ([`2026-11-13-unidad-t2b.md`](../plans/2026-11-13-unidad-t2b.md)) departs from §2.5 to
§2.8 in nine places.

23. The tools stream: `pg_dump` writes to its stdout and Python writes the file, and `pg_restore` reads
    the file from its stdin. A custom-format dump cut to 99%, 90%, 50% or 10% and fed through stdin to
    `pg_restore -f /dev/null` exits 1 every time, for a dump written to a file and one written through
    stdout (2026-11-13, a throwaway `postgres:16-alpine` with `--network none`), so the full read of §1.4
    still holds.
24. `db/volcados.py` takes a `Herramientas(prefijo, traducir_dsn)`: empty and the identity in the image;
    in tests, `docker exec -i` into the test's container and that container's own address. The password
    reaches the child through `PGPASSWORD` in its environment, never its arguments.
25. The restore and the switch take the database's name (`base="boe"` by default), so tests use a unique
    name on the shared test cluster.
26. `roles_demo.sql` runs through psycopg, as the tests already run it; the image needs no `psql`.
27. A publication happens after the run's row is written (DT2-2), so its failures cannot go into
    `corrida.avisos`: each is printed and written into `aviso.txt` as new, with the key
    `publicacion:<destino>:<Clase>`. A stopped 5434 (§9, answer 5) is a report line, not an item, since
    the owner stops the copy on purpose (item 40 adds one notice per stop).
28. The image sets `BOE_TUBERIA_DATOS=/datos` and `BOE_TUBERIA_IMAGEN` from its build argument; the env
    file on the Mac holds the two DSNs.
29. The wrapper reads its paths from `BOE_TUBERIA_FICHERO_ENTORNO`, `BOE_TUBERIA_REGISTROS` and
    `BOE_TUBERIA_ESPERA`, with §2.8's defaults, so tests run it against stubs.
30. `registrar_publicacion` takes `octetos` in place of `bytes`, which would shadow the builtin.
31. The switch recovers from what §2.5 leaves out. A switch stopped after it refuses connections and
    before its first rename leaves a `boe` nobody can open; one stopped between the two renames leaves
    no `boe`, so the demo has no database; one stopped before its drop leaves a `boe_vieja` that makes
    every later rename fail. `reparar` undoes all three, in a step between §2.6's steps 2 and 3 that
    runs whatever the run's result (the copy cannot wait for a run that publishes), and again before
    each restore. It drops `boe_vieja` only once `boe` answers, and otherwise switches back to it. Its
    failure is the item `reparacion:<Clase>`, exit 1, and the run goes on. `cambiar` undoes its own
    failures at once, between the renames and after them. It also ends the sessions of `boe_nueva`:
    one left open there (the run's own `comprobar_copia` connection, for instance) fails the second
    rename after the first has already taken `boe` away.

What building T2b changed, 2026-11-13. Eight more departures from §2.5 to §2.8 and the plan, found
while building and checked against the code.

32. `PATRON_DE_COPIA` is `boe-5433-????????T??????Z.dump`, the shape the run writes, so `rotar` never
    matches a backup the owner named by hand (`boe-5433-antes-de-x.dump`).
33. `tuberia.correr` takes the copy's database name as `base_copia` (default `boe`) beside
    `herramientas`, both test seams with the image's value as default. It goes to `reparar`,
    `restaurar_al_lado` and `cambiar`.
34. "5434 does not answer" (§9, answer 5) means a TCP connect to its host and port is refused, times out
    or finds the host or the network unreachable (`red/sonda.py`, the only layer the network guard lets
    open a socket). A name that does not resolve, or any connect error once something listens, is a
    failure: `reparacion:<Clase>` or `publicacion:copia_local:<Clase>`, exit 1. A DSN with no TCP host is
    not probed and does not count as stopped.
35. Steps 2b, 3 and 12 live in `comandos/copias_de_corrida.py`, which returns frozen values
    (`Reparacion`, `CopiaDeSeguridad`, `Publicacion`) that `comandos/tuberia.py` folds into its state.
36. `avisos_anteriores` skips a run with no `corrida_fuente` rows, as it skips a refused one. A run whose
    backup failed looked at no source, so the next run would otherwise announce every standing item as
    new.
37. `reparacion:<Clase>` is new in every run it repeats, like `publicacion:*`: the exit stays 1 and a
    notice that went quiet on the second day would hide that the copy is still broken.
38. Every tool failure, a missing program included, is a `VolcadoIlegible` that names the program, so a
    run never reports a bare `FileNotFoundError`.
39. The wrapper passes the notice to `osascript` as an `on run argv` argument (`system attribute` reads
    the environment as MacRoman and garbles accents), appends Docker's directories to launchd's `PATH`
    (`BOE_TUBERIA_RUTAS_DOCKER`), judges the notice's freshness with `! aviso -ot marca` in whole
    seconds, and exits 69 on its own refusals (environment file missing or not mode 600, Docker or 5433
    not ready within `BOE_TUBERIA_ESPERA`).
40. A stopped 5434 is also the item `copia_local_parada`, which step 2b adds to `corrida.avisos` (it runs
    before `registrar`). It is new only when the previous run's items lack it, so a stop gives one
    notice and not one per day. This amends item 27 and departure 5 of the plan: a DSN with
    `localhost:5434` (refused inside the container) or a mistyped port reads as a stopped copy, and
    without a notice the copy would never refresh and nobody would hear. The item changes neither
    `resultado` nor the exit code; the report line of step 12 stays.
41. A failure after `cambiar` put the new copy in place no longer reads as "nothing changed". The drop of
    `<base>_vieja` is left to `reparar` with the report line `LINEA_VIEJA_SIN_BORRAR` (`cambiar` returns
    `False`), a failed `publicacion` row of the copy is an item, and the dump is still published so it
    matches the copy that 5434 serves. `Publicacion` carries `fallos`, a tuple of keys, in place of one
    `fallo`. This amends step 12's "A failure keeps the old dump and the old copy", which now holds for
    failures before the switch.
42. Each backup first removes the `.parcial` files a killed run left (the run holds the lock, so no other run
    writes one), and `rotar` never deletes the backup this run just wrote: its name carries 5433's clock,
    and a clock behind the names of seven older backups would have sorted the new one first.

## 12. T2c: the web sees the runs, 2026-11-14

T2c is the third part of §3: a freshness line on `/` and `/cobertura` (data up to, last update,
status; overall design §2) and the web reloading its startup data when the copy changes (overall
design §1.4, §2 and §5). The owner asked for the most logical choice wherever the designs leave one
open. Each choice below is a decision with the alternative it rejects, and the owner can overturn
any of them.

### 12.1 What exists, measured

Code read at `345d66b`.

- The web opens one connection per request and closes it (`db/conexion.py:1-4`, `web/app.py:492-498`).
  After T2b's switch renames `boe_nueva` into `boe` (`db/volcados.py`, `cambiar`), the next request
  already lands on the new data. What stays old is what the web read once:
  - the period block that ends every chat card (B8), read with the pages role at startup
    (`comandos/web.py:165-180`, `web/app.py:380-396`) and passed as `Configuracion.periodo`
    (`web/app.py:434`, used at `:726`);
  - the closed lists the SQL review checks (D4), read with the chat role (`comandos/web.py:154-158`,
    `pregunta/esquema.py:339-371`) and passed as `Configuracion.listas_cerradas` (`web/app.py:437`,
    used at `:768`);
  - the schema text in the chat's prompt (`comandos/web.py:153`), which the baked model must match
    (DW-19, `comandos/web.py:186-192`);
  - the NIFs of `organo` that the pages leave unlinked (DW-17), read lazily on the first page and
    kept for the app's life (`web/app.py:500-521`);
  - the examples (a file), the translator and the quota, none of which come from the copy.
- The startup reads cost 2.64 s warm and 8.87 s cold on 5434, and 166.83 to 174.44 s on a copy
  throttled to 11 MiB/s (`hechos-medidos.md`, *The web's boot reads on a cold cache*). Nearly all of
  it is the two `nivel1` lists, which scan `concesion`; `esquema.LIMITE_LISTAS` gives them 5 min.
- Neither 5433 nor 5434 has `corrida` today: `0042` is merged and unapplied on 5433, and 5434 is
  restored from 5433 (read-only `SELECT to_regclass('public.corrida')` on 5433, 2026-11-14: NULL).
  The dump AWS restores at boot has no `corrida` either.
- On 5433 `boe` has oid 16384 (same query), the first oid a fresh cluster hands out. A copy
  rebuilt by hand through a new container's initdb should get the same oid, so the oid alone would
  not tell two copies apart. Unmeasured: only 5433's oid was read, and no rebuild of 5434 was tried.
- `roles_demo.sql` grants the pages role `SELECT` on the relations of `esquema.RELACIONES_PAGINAS`,
  in a block `pregunta/esquema.py` generates (`bloque_de_permisos`, `esquema.py:291-317`), and nothing
  on `corrida`. It runs after every restore: T2b's `restaurar_al_lado` runs the image's copy of it
  (`db/volcados.py:476-510`), `roles_demo.sh` runs it on the Mac's copy, and the AWS boot
  (`despliegue/aws/arranque.sh.plantilla:153`) runs it in AWS. The image is pinned to a commit the
  owner picks, so a copy restored by an image built before T2c gets no grant on `corrida`.
- A run's windows end at `ayer`, the day before its `hoy` in Madrid (`comandos/tuberia.py:449-492`),
  and `al_dia` means both sources ran without a stop, their windows hold nothing `pendiente`,
  `fallido` or `en_curso`, the weekly phases finished when due and no day is left to project
  (`comandos/tuberia.py:631-651`). "Newest" in `db/corridas.py` means the highest `id`
  (`db/corridas.py:15-17`).

### 12.2 What T2c builds

- `db/corridas.py` gains two readers for the web, read-only like the others, with the transaction
  left to the caller:
  - `sello(conn) -> Sello`: what identifies the copy's data, `(arranque, base, corrida)`, that is
    `pg_postmaster_start_time()`, the oid of the current database and the newest `corrida.id` (`None`
    when the table is missing, unreadable or empty).
  - `ultima_corrida(conn) -> UltimaCorrida | SinCorridas`: the newest run's `acabada_en` and
    `resultado`, and `al_dia_hasta`, the `hoy` of the newest `al_dia` run minus one day (`None` when
    no run was ever `al_dia`); or `SinCorridas(motivo)` with `sin_tabla`, `sin_permiso` or `vacia`.
  - Both ask `has_column_privilege` whether the role may read the columns before they select, so a
    missing grant becomes a state, where a `ProgrammingError` would have turned `/` into a 500.
  - `COLUMNAS_DE_LA_WEB = ("id", "hoy", "acabada_en", "resultado")`, the only columns the web reads.
- `pregunta/esquema.py`'s generated block grants the pages role `SELECT` on those columns of
  `corrida`, inside a `DO` block that does it only when `public.corrida` exists. `roles_demo.sql`
  carries the regenerated block.
- `web/recarga.py` (new): `Cargado`, the startup data that can change (`sello`, `periodo`,
  `listas_cerradas`), and `Recarga`, which holds the current `Cargado` and replaces it. Each request
  calls `Recarga.tocar()`. When a minute has passed since the last check and none is running, it
  starts a daemon thread that reads the `sello`; when the `sello` differs from the one it holds, the
  thread reads a new `Cargado` and swaps it in with one assignment. A failure keeps the old one, and
  the next check tries again, after a wait that doubles with each failure in a row up to 32 minutes
  (`MULTIPLO_MAXIMO`) and drops back to a minute at the first check that ends well. The thread runs the `leer_sello` and `leer` callables it was given, so
  the module opens no connection itself.
- `web/frescura.py` (new): `linea(UltimaCorrida | SinCorridas) -> str`, pure.
- `web/app.py`: `leer_cargado(conn_paginas, conn_chat, *, reloj)`, the one sequence that reads a
  `Cargado` (the `sello` first, then the period, then the lists), used at startup and by every
  reload; `Configuracion.cargado`, the `Cargado` the app starts with; `crear_app` builds the
  `Recarga` and calls `tocar` from a global dependency; the reload's connections carry
  `CONEXION_DE_LA_RECARGA` (10 s to connect, a silent connection dropped after about 60 s through TCP
  keepalives), so a network that drops packets cannot hold the thread for the system's two hours of
  keepalive; the chat reads the period and the lists from `Recarga.actual`, once per question; the
  `organo` NIFs are read again once the `sello` changes; `/` and `/cobertura` read `ultima_corrida` on
  their own connection and pass the line to the template.
- `comandos/web.py`: the startup opens both connections, reads the schema text and then
  `leer_cargado`, and passes the `Cargado` to the app. Its exit messages and `web.listo` stay as they are.
- Two events: `web.recarga` (INFO: which parts of the `sello` changed, the period's line count, the
  seconds of the lists and of the whole reload) and `web.recarga_fallida` (WARNING: the step,
  `sello`, `lectura` or `hilo`, the exception's class and `espera_s`, the wait before the next
  check), neither with a row, a DSN or a psycopg message. `hilo` is a thread that would not start; the request that asked for it still answers
  (Task 2's review).

### 12.3 Decisions

All reversible: T2c adds no migration and no table.

- DT2c-1. No migration. The pages role gets a column grant on `corrida` in `roles_demo.sql`, which
  already holds every grant the copies need. Rejected: the view §2.1 and §3 mention, which would be
  `0043`, wait for the owner to apply it on 5433 and freeze, for four columns a grant already limits.
- DT2c-2. The grant runs only when `public.corrida` exists. Rejected: an unconditional `GRANT`, which
  stops `roles_demo.sql` on every copy restored from a dump without `0042` (5434 today, the AWS boot's
  dump), and with it the restore.
- DT2c-3. The web watches a `sello` of three parts and reloads whenever it differs from the one it
  holds. The newest run's id alone misses a copy restored by hand (no new run, or no runs table
  at all, as today) and a restore in AWS of a Mac dump whose newest id is lower than AWS's own runs.
  The database oid catches a restore beside and switch; the postmaster's start catches a copy rebuilt
  through initdb, which keeps oid 16384 (§12.1). A restart of the copy also reloads, which costs one
  read and changes nothing. Rejected: "a newer run" read literally (overall design §5). On a copy
  whose pages role cannot read `corrida` the `sello`'s run part is always `None`, so where a run writes
  the served database in place (AWS) only a restore or a restart reloads; this binds T3
  (`pendientes.md`).
- DT2c-4. The check rides on requests, at most once a minute, and runs in a daemon thread, as does
  the reload, so a visitor never waits for it. Rejected: reading in the request's own thread, which
  holds one visitor for the whole startup read (8.87 s cold on 5434, about three minutes on the
  throttled copy); and a timer thread that polls forever, which wakes the database every minute with
  nobody on the demo. A thread is not `async`: FastAPI already runs every endpoint in its thread pool.
  What follows from it: the request that triggers a check, and every request until the thread ends
  (seconds, about three minutes on the throttled copy), still gets the old period and lists next to
  pages that already read the new copy; and a copy nobody visits is never checked, which costs nothing
  since nobody sees it.
- DT2c-5. A reload replaces the period, the closed lists and the `organo` NIFs. The schema text stays
  as read at startup: it changes only with a migration, and the prompt it builds must match the model's
  baked prompt (DW-19), so a migration that reaches the copy still needs the web restarted, as today,
  and maybe a model baked again. Rejected: reloading it, which would mean checking `/api/show` and
  warming the model again under a running web.
- DT2c-6. "Data up to" is the day before `hoy` of the newest `al_dia` run: every window of that run
  ended at its `ayer` with nothing open. Rejected: `corrida_fuente.hasta`, the end of a window even
  when its days failed; and the newest `hecho` day of `cola_de_trabajo`, which moves back while a
  run re-sweeps BDNS's 120 days (in AWS the run writes the database the web reads) and hides a gap
  below it.
- DT2c-7. The line is page furniture, not one of the command's lines: `cobertura` prints what it
  printed before, and the page's lines (`class="ln"`) are still exactly the command's. Rejected:
  printing it from `cobertura`, which describes `v_cobertura` and runs against 5433.
- DT2c-8. The line reads the newest run on every view of `/` and `/cobertura`, on the page's own
  connection, just after the page's data and in a transaction of its own: a privilege check and two
  reads ordered by `id`. Where a run writes the served database in place (AWS), a run that commits
  between the two reads puts a newer line next to an older table, for one view. Reading both in one
  `REPEATABLE READ` transaction would close that, at the cost of changing `cobertura.leer_cobertura`,
  which the command shares *(since 2026-12-23, PROGRESS.md §130, only `/cobertura` calls it; `/` reads its rows with
  `CONSULTA_PERIODO`)*; on the Mac the copy changes only by a switch, which ends every session.
  Rejected: keeping it in `Cargado`, which can lag a minute plus a reload behind the page.
- DT2c-9. Without a runs table, or with an empty one, the line says the copy records no run of the
  pipeline and was loaded by hand; with a table the pages role cannot read (a copy restored by an
  image built before T2c), it says the copy does not let the web read its runs. Rejected: no line,
  which looks the same as a page that forgot it.
- DT2c-10. The `sello` of `Configuracion.cargado` is `None` by default, and an app without a `sello`
  does not watch the copy. `comandos/web.py` always passes the one it read. Rejected: a default that watches, which would
  make every test app reload its period from the database behind the test's back.
- DT2c-11. A reload that fails keeps the data the web holds, and the next check tries again after a
  wait that doubles with each failure in a row (2, 4, ... up to 32 minutes; the lead's review, N-1,
  since a read that keeps failing would rescan `concesion` every minute). Its event names the step and the exception's class only. An uncaught
  exception in a thread would print its traceback, psycopg's message included, so the thread catches
  everything it raises.

### 12.4 What the line says

One line under the title of `/` (inside the block about what is loaded) and of `/cobertura`:

- a run: `Última corrida de la tubería: 2026-11-14 09:12 (hora de Madrid), al día. Datos al día hasta
  el 2026-11-13.` The result reads `al día`, `incompleta`, `fallida`, `parada por un dato incoherente`
  or `rechazada`. With no `al_dia` run ever, the second sentence reads `Ninguna corrida ha quedado al
  día todavía.`
- no runs table, or an empty one: `Esta copia no registra ninguna corrida de la tubería: sus datos se
  cargaron a mano.`
- a table the role cannot read: `Esta copia no deja a la web leer sus corridas.`

"Last update" (overall design §2) is read as the newest run's end, whatever its result, so a
`rechazada` run that changed nothing still shows as the last run; the label says "Última corrida",
not "última actualización de los datos", and the second sentence carries the data's own date.
Rejected: the end of the newest run that published, which would hide a run that failed. The time is
`acabada_en` in `dominio.calendario.ZONA_DE_MADRID`. A hung or stopped schedule shows
as an old date, and the line does not judge its age. T2b's parked hang (`pendientes.md`) stays open:
the line makes it visible and does not end it. *(2026-11-14, T2d: the line now says when the data is
behind, and the wrapper ends a run that hangs; §13.)*

### 12.5 Tests

| test file | `db` | behaviour | mutation |
|---|---|---|---|
| `tests/db/test_corridas.py` | yes | `ultima_corrida`: `sin_tabla` before `0042`, `vacia` with no rows, the newest run's result and the newest `al_dia` run's `hoy` minus one | `hoy - 1` to `hoy` |
| same | yes | `ultima_corrida` and `sello` as a role without the column grant: `sin_permiso`, and `corrida` is `None` | drop the privilege check |
| same | yes | `sello` changes with a new run, and differs between two databases of the same cluster | drop the oid |
| `tests/db/test_roles_demo.py` | yes | the pages role reads the four columns of `corrida` and is refused `avisos`; the chat role reads nothing of it; the file runs on a database without `corrida` | drop the `IF` |
| `tests/pregunta/test_esquema.py` | no | the generated block grants exactly `COLUMNAS_DE_LA_WEB` | add a column |
| `tests/web/test_recarga.py` (new) | no | no check before the minute; one check at a time; the same `sello` reads nothing else; a new one swaps the data; a failure keeps it and logs the class only; no `sello`, no check | `<` to `<=` on the minute, and others |
| `tests/web/test_frescura.py` (new) | no | the line for each result and each `SinCorridas` | change a word |
| `tests/web/` (a page test) | yes | `/` and `/cobertura` show the line, other pages do not; after a run is inserted and the minute passes, the chat's period and the unlinked `organo` NIFs are read again | drop the `tocar` dependency |
| `tests/comandos/test_web.py` | no | the startup reads the `sello` before the period and passes it to the app | read the `sello` after |

## 13. T2d: the loose ends before the run goes unattended, 2026-11-14

The owner will apply `0042` to `0044` on 5433, install the launchd job and watch the first scheduled run.
Three gaps that earlier reviews parked in `pendientes.md` close first: nothing bounds a run that hangs,
the freshness line does not judge the data's age, and `proyeccion.ventana_fallida` still carries an
exception's message. The owner asked for the most logical choice wherever one is open. Each decision below
names the alternative it rejects, and T2d adds no migration.

### 13.1 What exists, measured

Code read at `7474829`. Zero live requests and no SQL against 5433 or 5434.

- The wrapper (`despliegue/mac/tuberia.sh`) bounds nothing it calls. `listo` runs `docker info` and
  `docker inspect` with no limit, and `BOE_TUBERIA_ESPERA` bounds the loop only between probes that return.
  `caffeinate -is docker run ...` runs in the foreground with no limit, and so does `osascript`.
- launchd has no key that limits a job's run time: `TimeOut` "is no longer implemented" and `ExitTimeOut`
  applies only when launchd itself stops a job (`man launchd.plist`). It starts no second instance while
  the wrapper runs, so a hung wrapper stops every later run. When the job's main process dies, launchd kills
  what is left in its process group (`AbandonProcessGroup`).
- Inside the container, `pg_dump` streams through `Popen` with no timeout (`db/volcados.py`, `_volcar_en`) and
  `pg_restore` runs through `subprocess.run` with no timeout (`_pg_restore`). Every connection comes from
  `conectar`, which adds `-c jit=off` and nothing else: no `connect_timeout`, `lock_timeout` or
  `statement_timeout` (`db/conexion.py`).
- What a run takes. On a clone of 5433 with no network, the backup took 51.6, 39.3, 88.7 and 42.5 s and the
  publication 279.2, 268.6, 53.1 and 278.7 s (`PROGRESS.md` §101, runs 1 to 4; run 3 published the dump alone).
  The `entidades` recompute took 74 s (§99) and 99.2 s (§101). The fill is network time: requests start at
  least 1.0 s apart (`red/cliente.py`, `PAUSA_POR_DEFECTO`), so a daily BDNS window of about 406 requests at
  worst takes about 7 min, and a weekly deep re-sweep of about 3,853 requests at worst a little over an hour
  (§1.3). Fill passes repeat with no cap of their own (§9, answer 2). A BDNS maintenance window answers each
  request after about 60 s with three retries, and the breaker stops the source after three failed days, about
  12 min (§9, answer 3). BOE took 486 s for 14 days in §95's load, about 35 s a day.
- `docker stop` reaches the run. On 2026-11-14 a throwaway `ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim`
  (`--network none`, the image the `tuberia` stage starts from) ran `uv run python` as PID 1 with a SIGTERM
  handler; `docker stop -t 30` returned in 0.08 s and the container's exit code was 143. So `uv run` passes
  SIGTERM on, and `registro.correr` turns it into `SystemExit(143)` (`comandos/registro.py:128-132`).
- What a `SystemExit` leaves behind, read in the code: `_correr_con_cerrojo` closes the connection, which ends
  the session and its advisory lock; `_procesar_uno` leaves the day it holds `en_curso`; `volcar` deletes its
  `.parcial`; `restaurar_al_lado` drops `<base>_nueva`; `publicar` deletes `boe_demo.dump.nuevo`; `_main`
  writes no `aviso.txt`, since it catches `Exception` only. A `SIGKILL` skips all of it.
- What the next run already recovers from a run that died: a day left `en_curso` is charged one attempt
  (`cerrar_huerfanas`, §9 answer 4); a lock dies with its session; a switch stopped halfway is undone by
  `reparar` at step 2b, and a leftover `<base>_nueva` is dropped by the next restore; a backup's `.parcial` is
  deleted by `borrar_parciales`, and a leftover `boe_demo.dump.nuevo` is replaced by the next publication. The
  run leaves no `corrida` row, and the next one reads L0 from the last finished projection's cutoff, so it
  projects what the dead run fetched (§11, item 18). Only the first run ever has no cutoff to read; that case
  is the owner's, `despliegue/LEEME.md` step 5.
- Exception text in events. `proyeccion.ventana_fallida` carries `error`, `str(exc)[:400]`, at three sites
  (`comandos/proyeccion.py`, the range and the reprocess, and `comandos/proyeccion_boe.py`), next to `motivo`,
  the class. `proyeccion.rango` and `proyeccion.parada` spread the summary into the event, and the summary's
  `motivos_de_fallo` holds `describir(exc)[:400]` for each failed window: the same message. `cola.trabajo`
  carries `error`, the text the queue row stores in `ultimo_error` (`texto_del_fallo`, or the ledger's cause
  and the sweep's motives), and `barrido.dia` carries the ledger row's `error` (`describir` of
  `_FALLOS_DE_UN_DIA`, which holds no psycopg error). Every other event names a class: `comando.excepcion`,
  `http.*`, `web.error`, `web.recarga_fallida`, `tuberia.*`; `chat.pregunta` leaves the error field out
  (`pregunta/flujo.py`, `linea_de_registro`).
- `db.corridas.ultima_corrida` returns the newest run's `acabada_en` and `resultado` and `al_dia_hasta`;
  `web/frescura.py` prints them and judges nothing.

### 13.2 What T2d builds

1. The wrapper bounds the run and every call it makes.
   - `con_plazo N orden...` runs an order in the background and waits for it in one-second steps. After N
     steps it sends `TERM`, one step later `KILL`, and returns 124.
   - Each `docker info` and `docker inspect` of the wait gets what is left of `BOE_TUBERIA_ESPERA` (at least
     one step), so the wait is bounded whatever Docker does. `osascript` gets `BOE_TUBERIA_GRACIA`.
   - `docker run` goes to the background and the wrapper waits for it in one-second steps, up to
     `BOE_TUBERIA_PLAZO` steps (21,600 by default, about 6 h of awake time). When they run out it writes a line
     to the day's log, runs `docker stop --time GRACIA boe-tuberia` bounded to twice `GRACIA`, waits up to
     `GRACIA` steps for the client and then kills it. It posts a notification and exits 124.
   - A `TERM`, `INT` or `HUP` to the wrapper (`launchctl kickstart -k`, `bootout`, a Ctrl-C) runs the same
     stop, posts a notification and exits 128 plus the signal's number.
   - `BOE_TUBERIA_PLAZO` and `BOE_TUBERIA_GRACIA` (60 by default) are checked as `BOE_TUBERIA_ESPERA` is: a value
     that is not a positive whole number is a refusal, exit 69.
2. `db/volcados.py`: `Herramientas` gains `plazo`, in seconds (`PLAZO_DE_UNA_HERRAMIENTA`, 1,800). Each
   `pg_dump` and each `pg_restore` that runs past it is killed and raises `VolcadoIlegible` naming the
   program and the bound. The run already records that class: a backup that times out ends the run `fallida`
   with `copia:VolcadoIlegible`, and a publication's own keys say which stage.
3. The run's sessions: `tuberia.configuracion` adds `connect_timeout=10`, `-c lock_timeout=5min` and
   `-c client_connection_check_interval=10s` (added in review, §13.6 point 12) to both DSNs.
   Every connection the run opens inherits them: `conectar` keeps the DSN's `options` and appends its own, and
   `volcados` builds its DSNs from the one it receives. `pg_dump` and `pg_restore` get the process's
   environment with the five `PG*` variables of the DSN (`volcados.entorno`), and neither `options` nor
   `connect_timeout` is among them, so neither tool changes.
4. The freshness line: `UltimaCorrida` gains `leida_en`, the database's `now()` read with the runs. When
   `al_dia_hasta` is more than two days before `hoy_en_madrid(leida_en)` (`frescura.ATRASO_TOLERADO`), the
   second sentence says so (§13.4).
5. Events: `proyeccion.ventana_fallida` loses `error`; `proyeccion.rango` and `proyeccion.parada` lose
   `motivos_de_fallo`. The summary the functions return keeps it, so the commands' printed lines, the run's
   `sin_proyectar` reasons and the tests that read the summary see the same text. The catalogue
   (`2026-10-20-registro-design.md` §3) changes with them.

### 13.3 Decisions

- DT2d-1. The end-to-end bound lives in the wrapper, the one process outside Docker. Rejected: a deadline
  inside the container, which cannot act when Docker itself hangs; a launchd key, which does not exist; GNU
  `timeout` from Homebrew's coreutils, a new dependency on the Mac.
- DT2d-2. The bound is 21,600 one-second steps, about 6 h. A weekly run today takes about 1 h 20 min if each
  request costs the one second that `red/cliente.py` leaves between starts (`_ritmo`): the deep re-sweep's
  3,853 requests, the daily windows, and under 10 min of backup, recomputes and publication. That figure is a
  floor, because BDNS's latency per page is not measured. Six hours would give each of the deep re-sweep's
  3,853 requests about 5.6 s, and somewhat less once the daily windows' requests and the other work count. That leaves room for the queue to grow and for one or two maintenance breaks.
  Watch the step seconds in `corrida.cuentas`: when a weekly run passes 3 h, raise the bound or shorten the
  run. Rejected: 2 h, which a catch-up after weeks off could reach; 24 h or more, which would let a hang
  swallow the next day's run.
- DT2d-3. The wrapper counts steps, not wall time. Each step counts one however long it lasted, so a Mac that
  sleeps mid-run (lid closed on battery, where `caffeinate -s` does not hold) does not use up the bound, and
  the Docker VM sleeps with it. A loaded machine stretches steps a little, so the bound is "at least" 6 h.
  Rejected: `$SECONDS`, wall time, which would stop a healthy run after a night asleep.
- DT2d-4. When the bound runs out, the container gets `docker stop`: SIGTERM, which ends the run through
  `SystemExit(143)` and its `finally` blocks, and SIGKILL from the daemon after `GRACIA` seconds. Rejected:
  killing only the `docker run` client, which leaves the container running and holding the run lock.
- DT2d-5. A run the bound stops writes no row, unless it was already publishing: `correr` writes the row
  just before the publication (step 11), so a stop during publication leaves it written. The record is the day's log line, the notification, and the
  web's line, which keeps showing the previous run and now says the data is behind (DT2d-11). Rejected:
  catching the signal in `correr` to write a `fallida` row. The database may be what hangs, the grace would be
  spent waiting on it, and a row written from the middle of a step needs rules for what its source rows say.
- DT2d-6. A stop the daemon does not answer within twice `GRACIA` is given up: the wrapper kills its own
  clients, says in the notification that the container may still run, and exits 124. The next start then
  fails on the name `boe-tuberia` with code 125, which already posts a notification every day. Rejected:
  removing a running `boe-tuberia` at start, which would kill a run the owner started by hand (*La tubería a
  mano* uses the same name on purpose).
- DT2d-7. The wrapper stops the container on its own `TERM`, `INT` and `HUP`. `LEEME` said nobody had checked
  whether `kickstart -k` stops the container; now the wrapper does it, and a `bootout` that kills the wrapper
  after launchd's `ExitTimeOut` still leaves the daemon's stop running.
- DT2d-8. `pg_dump` and `pg_restore` get 1,800 s per call, about 20 times the slowest backup and six times the
  slowest whole publication measured. A tool that hangs becomes a failure the run records in its row, where
  the wrapper's bound would leave none. Rejected: `pg_dump --lock-wait-timeout` alone, which bounds the lock
  wait but not a stalled stream or a restore.
- DT2d-9. The run's sessions get `lock_timeout` 5 min, `client_connection_check_interval` 10 s and
  `connect_timeout` 10 s. Under the run lock no writer competes, so a wait for a lock means a session outside
  the protocol, an open `psql` transaction for instance. The lock timeout turns it into a failed step
  (`LockNotAvailable (sqlstate 55P03)` in the report) instead of a run stopped by the wrapper with no row.
  The lock timeout does not free the run lock, and neither does the wrapper's bound by itself: killing a
  client leaves its server backend running the statement, and that session keeps the advisory run lock
  (`db/cerrojo.py`) until the statement ends, so every later run would exit 3. A reviewer reproduced it on a
  throwaway Postgres 16: a client took the lock, ran `pg_sleep(20)` and died to `SIGTERM` in 0.12 s, and a new
  session could not take the lock until the sleep ended. The client check interval is what frees it: while
  a statement runs, the server polls the client's socket every 10 s, sees that the client is gone, cancels
  the statement and ends the session. `tests/comandos/test_tuberia_cliente_muerto.py` kills a real client
  inside `pg_sleep` and shows the lock free within 30 s; without the option it stays held. The poll costs one
  check per interval. The setting exists since Postgres 14, and 5433, 5434, the test image and RDS are all 16.
  It needs an operating system that reports a closed socket (Linux, which the Docker VM and RDS are). Its
  limit: it acts only when the client has gone. A live session outside the protocol that holds a lock is
  still the `lock_timeout` case. Rejected: `statement_timeout`, since a legitimate statement grows with the
  data (`entidades` went from 74 to 99.2 s) and any cap would need tuning.
- DT2d-10. The container gets no deadline of its own. Rejected: a time cap in `Cliente` that stops a pass as
  the request cap does. `corrida_fuente.parada` accepts only `bloqueo`, `tope` and `fallos_seguidos` (`0042`'s
  `CHECK`), so it needs `0045` or a false `tope`.
- DT2d-11. The line says the data is behind when "data up to" is more than two days before today in Madrid.
  After the 09:00 run "data up to" is yesterday, and before it the day before yesterday; one failed or missing
  run turns the line at the next midnight, about 39 h after the last run that got `al_dia`, near the overall
  design's 36 h. Rejected: hours since the newest run ended, which a run that ends daily without reaching
  `al_dia` would keep fresh; hours since the newest `al_dia` run ended, a second reading whose threshold a long
  weekly run would approach (24 h plus that run's length is normal).
- DT2d-12. "Today" is the database's `now()`, read in the same transaction as the runs. Rejected: the web
  process's clock, a second clock beside the one that wrote `acabada_en`.
- DT2d-13. `cola.trabajo` and `barrido.dia` keep `error`. It is the text their row stores, it already went
  through `texto_del_fallo` or holds no psycopg error, and it is the only reason those events give. Making
  them carry a class only changes two dashboards of the catalogue, which is the owner's call
  (`pendientes.md`).
- DT2d-14. `comandos/tuberia.py` changes only in `configuracion`. Splitting it, as T2b's review proposed, still
  waits for the owner.

### 13.4 What the line says

When the data is behind, the second sentence becomes `Datos al día hasta el 2026-11-10, hace 4 días: más
atrasados de lo que deja la corrida diaria.` The count is today in Madrid minus "data up to". At two days or
less the sentence stays `Datos al día hasta el 2026-11-13.`, and with no `al_dia` run ever it stays `Ninguna
corrida ha quedado al día todavía.`

### 13.5 Tests

| test file | `db` | behaviour | mutation |
|---|---|---|---|
| `tests/despliegue/test_mac.py` | no | a `docker info` that hangs ends the wait within `BOE_TUBERIA_ESPERA` (exit 69); a `docker run` that hangs is stopped with `docker stop --time` after `BOE_TUBERIA_PLAZO` steps, exit 124, a log line and a notification; a `docker stop` that hangs too still ends the wrapper; a `TERM` to the wrapper stops the container, exit 143; a bad `PLAZO` or `GRACIA` is refused | drop the `docker stop`; `-ge` to `-gt` on the steps |
| `tests/db/test_volcados*.py` | no | a fake `pg_dump` or `pg_restore` that sleeps past `plazo` is killed and raises `VolcadoIlegible` naming the bound, leaving no `.parcial` | drop the kill |
| `tests/comandos/test_tuberia.py` | no and yes | `configuracion` adds the three session settings to both DSNs and keeps what they carry; a connection opened from it shows `lock_timeout` 5 min, `client_connection_check_interval` 10 s and `jit` off | drop the option |
| `tests/comandos/test_tuberia_cliente_muerto.py` | yes | a client run with the DSN from `configuracion` takes the run lock and sleeps inside a statement; killed with `SIGKILL`, the lock is free within 30 s; with a plain DSN it is still held | drop the interval |
| `tests/web/test_frescura.py` | no | two days behind is not late, three is; the day is Madrid's, across midnight | `>` to `>=` |
| `tests/db/test_corridas.py` | yes | `ultima_corrida` returns `leida_en` from the database | return the run's end |
| `tests/comandos/test_proyeccion*.py` | yes | `proyeccion.ventana_fallida` has no `error`; `proyeccion.rango` and `proyeccion.parada` have no `motivos_de_fallo`, which the returned summary keeps | put `error` back |

### 13.6 What building T2d changed, 2026-11-14

Twelve departures from §13.2 and §13.3, found while building and reviewing, each checked against the code.

1. `con_plazo` makes five uncounted polls a tenth of a second apart before its counted steps, so a quick
   `docker info` does not cost a whole second. The bound is the counted steps plus about half a second.
2. Each probe of the wait gets what is left of `ESPERA` but at least five steps (`SONDA_MINIMA`), where §13.2
   said one. With one, the last probe of the wait was cut on a loaded machine: the wrapper's tests failed with
   69 under `-n 10`. A probe can therefore overrun `ESPERA` by five steps plus its `TERM` and `KILL`.
3. The stop is `docker stop -t GRACIA`. `--time` works but Docker now prints that it is deprecated.
4. The plist sets `ExitTimeOut` to 300. A slow stop spends about four times `GRACIA` (the stop, its bound, the
   wait for the client and the notice) and a few seconds more, about 243 s at the default, and launchd kills the job's process group that
   many seconds after its `TERM`. Without the key, a `bootout` or a `kickstart -k` could cut the stop short.
   This replaces DT2d-7's "a `bootout` that kills the wrapper after launchd's `ExitTimeOut` still leaves the
   daemon's stop running", which nobody measured.
5. A signal that arrives once the run has ended, or a run that ends during the bound's last step, stops
   nothing: the wrapper logs it and exits with the run's own code, and never says the container may still run.
   So the signal traps stay set until the wrapper exits. A second signal during a stop does not repeat it.
6. `BOE_TUBERIA_ESPERA`, `BOE_TUBERIA_PLAZO` and `BOE_TUBERIA_GRACIA` longer than nine digits are refused:
   bash 3.2's arithmetic wraps them to negative numbers.
7. Every path that ran the container ends the day's log with `fin con código N`, and the log says when the
   client of `docker run` had to be killed. The log and the notice speak of steps of one awake second, not of
   seconds.
8. A `docker inspect` that hangs is reported as Docker not answering, not as an unhealthy 5433.
9. The run's DSNs keep a `PGOPTIONS` the environment sets when the DSN has no `options` of its own: putting
   `-c lock_timeout` into the DSN would otherwise hide it from `conectar`. An owner's own `lock_timeout` there
   is overridden, since ours goes last; an owner's `connect_timeout` in the DSN wins over ours.
10. A DSN psycopg cannot parse is a refusal (`ConfiguracionIncompleta`, exit 2) naming the variable and never
    its text. Before, the run failed later with exit 1.
11. Measured on this Mac's Docker on 2026-11-14, with a copy of the wrapper, a shim that ran a throwaway
    `ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim` (`--network none`, a Python that sleeps) in place of
    `boe-tuberia:fijada`, the real `docker inspect` of `boe-agent-db-1` and the real `caffeinate`, and an
    `osascript` shim that recorded instead of posting. With `BOE_TUBERIA_PLAZO=8` the wrapper stopped the
    container nine seconds into the run and exited 124 after 11 s in all; with a `TERM` to the wrapper it
    exited 143 one second later. Both times the container was gone, `--rm` removed it, the marker was deleted
    and the notice was recorded.
12. The lead's review before the merge found that DT2d-9 was wrong in two places and fixed it. A session whose
    client was killed keeps the run lock until its statement ends, so neither `lock_timeout` nor the wrapper's
    bound frees it, and the next 09:00 run would exit 3. The run's sessions now also carry
    `client_connection_check_interval` 10 s, and a test kills a client inside a statement and checks the lock.
    The review also corrected DT2d-2: 1 h 20 min assumes one second per request, which is a floor, not a
    measurement of BDNS.
