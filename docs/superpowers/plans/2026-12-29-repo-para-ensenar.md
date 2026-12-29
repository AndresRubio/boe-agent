# Getting boe-agent ready to show

Written 2026-12-29 on `main` at `4a9f1a6`, after a review of the whole repository. Stage 1 is
partly built. Each stage gets its own branch and pull request, and each decision in the table below is the owner's.

The engineering is good enough to show today. The first impression needs work: the README describes October,
visitors cannot run the demo, and the metrics page prints database view names. There were also a few small bugs that
would embarrass a project about trustworthy figures. Stages 1 to 4 fix all of it. Stage 5 can wait until after the
link is shared.

## State on the day of the review

| Check | Result |
|---|---|
| `ruff check`, `mypy` | both clean |
| Offline suite, `uv run pytest -n auto` | 6,461 passed in 6 min 17 s, with other work running on the Mac |
| Smoke layer | 3,075 passed |
| Keys or tokens in the 68 commits since the security review of 2026-12-03 | none found by pattern search |
| Repository | public since 2026-12-03, 0 stars, no topics, no release |
| Size | `src/` 30,286 lines, `tests/` 90,128, `docs/` 671,000 words, `PROGRESS.md` 165,000 words |

The code was read in five slices: `db/`, the domain and parsers, the commands, the web with its deployment, and the
tests. The tests and the migrations were sampled, not read line by line. The AWS stack was read and never run. Items
marked **(reproduced)** were run or confirmed at the line by a second reader. The rest come from one reviewer who gave
evidence, and each needs a failing test before its fix.

## Decisions for the owner

| # | Question | Options | Recommendation |
|---|---|---|---|
| 1 | May the demo's pages show names and formatted figures? On 2026-10-07 you chose figures "exactly as the command prints them, with no reformatting" ([design](../specs/2026-10-07-demo-interfaz-design.md)). | Keep that rule, or let pages print `8.344.799.718,43 €` and the payer's name, with the exact figure still reachable. | Change it. The rule suited an internal tool. A Spanish reader sees `2.525%` as two thousand five hundred. |
| 2 | What to do about the address beside a masked tax ID in the BOE test files. | Keep it, or fabricate it as the names are. | Fabricated 2026-12-29, at the owner's word. |
| 3 | What language should the front door use? | English, Spanish, or English with a Spanish summary. | English with a five-line Spanish summary at the top. The code stays in Spanish, and the README says why. |
| 4 | How do people try the demo? | Screenshots and a short recording, a sample database they run locally, or a public web address. | The first two. A public address waits for the hardening listed in stage 3. |
| 5 | What happens to the 836,000 words of specs, plans and log? | Move them out, or keep them behind a short guide. | Keep them. 218 files cite `docs/superpowers/`, and 31 of them are frozen migrations that cannot be edited. A one-page guide solves the reader's problem. |

## Stage 1: small fixes before sharing the link

**Items 1 to 8 were built on 2026-12-29** (`PROGRESS.md` §138, branch `worktree-arreglos-antes-de-ensenar`). Items 9 and
10 wait for a separate go-ahead.

1. A crafted link could put invented figures on the site (reproduced). A line break inside `/buscar?q=` or
   `/ficha?q=` was drawn as a report line, so a link could show "adjudicado sin concurso 99/100 = 99.000%" with a red bar
   inside the site's own card. The text was escaped, so it was no script injection.
2. The address beside a masked tax ID in the BOE fixtures (reproduced). It is fabricated now, and
   `test_fixtura_boe.py` checks it.
3. `--help` ran the command (confirmed in the code). `taxonomias`, `entidades`, `convocantes`, `organos` and `rutas`
   never looked at their arguments. With `BOE_AGENT_DSN` set, `--help` took the lock, applied pending migrations and
   wrote. The sweeps, projections and queue checked for a reversed date range only after connecting. This plan first
   asked for an `argparse` parser in each command. The commands parse by hand on purpose ("sin argparse (casa)", in
   `comandos/cola.py`), so what was built keeps that style and every exit code: `--help` lives once in `registro.correr`,
   and the dates are read in `comandos/argumentos.py`. An index at `python -m boe_agent` is left out. It is a new feature,
   and it needs an agreed exception to the rule that every entry point lives in `comandos/`.
4. The suite crashed without Docker (reproduced). `tests/conftest.py` built the container outside the `try` that
   skips. Four cases also needed Postgres without the `db` mark, so the "no Docker" layer started containers.
5. The client introduced itself with a dead link (reproduced). `red/cliente.py` sent `github.com/boe-agent` to a
   public administration, and that address returns 404.
6. Refused requests were sent three times (reproduced). Status 400, 403 and 429 were all retried. Only 408, 429 and
   5xx are now, and `Retry-After` in seconds is honoured.
7. A read stayed open during downloads (confirmed in the code). `guardar_documento` and the BOE
   `registrar_observacion` returned `"sin_cambios"` without closing their transaction, so the next document could be
   stamped with a time from before its own download.
8. "Hand labels" that a model wrote (reproduced). `dominio/ruta_concesion.py` said "etiquetas a mano", and the
   `etiquetador` column says `claude-opus-5-5` in all 571 rows.
9. Amounts and names in the BOE parser: count before fixing. `1.23,45 euros` is read as 123.45 (reproduced), a second
   `Nombre` in the same group silently replaces the first, and `ACME, S.A.` is stored as `ACME, S.A`. The first two were only seen
   on invented input. Run a read-only count over the stored BOE documents. If there are cases, malformed amounts and
   double names go to quarantine. The trailing dot changes stored names and keys, so it needs a parser version and a
   re-projection, which is a separate decision.
10. GitHub settings. The description reads "Real system to show and control government". Suggested: "Audits Spanish
    public spending (BDNS grants, BOE contracts) with figures that state their own coverage". Add topics, turn on
    Dependabot alerts, turn off the empty wiki, delete the merged branch `factory/audit-fixes`, and correct the CI comment that calls the
    repository private. Add the `docker` and `uv` ecosystems to Dependabot.

## Stage 2: pages a stranger can read

Decision 1 comes first, and the demo's design has to change before the code does.

`/metricas` matters most. It opens with 24 rows of loading status, its first ranking is titled
`v_metrica_concentracion_convocante`, and the largest payer is "135". It needs plain titles, payer names, Spanish number
format, and one sentence per table saying what it shows.

The home page lists 642 progress bars. One summary line per ledger is enough there, with the detail left in `/cobertura`.
That page, `/retrasos` and the dossier (`/ficha`) need plain labels for terms such as "bandera blanda", "descartes de L0"
and "p50".

Smaller repairs go in the same stage. The grey text has 2.56:1 contrast where the accessibility standard asks for 4.5:1,
the site has no icon, tab titles are lower case, and a page that times out shows the word `QueryCanceled`.

Two pages are slow. `/retrasos` took 14 to 22 s and one dossier 19 to 47 s, and each answered 503 once at load average 90.
The Mac was busy throughout, so measure on a quiet one first. The stored figures of `0048` already sped up `/metricas` and
`/cobertura`, and the same approach may work here.

The cause is in `web/forma.py`. The commands turn data into text, and the web parses that text back with 14 rules
to draw it (D4 in `pendientes.md`). That design caused bug 1 of stage 1. Have the commands return typed
blocks that the terminal and the page each render. Start with `/metricas` alone and extend it if the result convinces.
Tax IDs are masked today on whole lines, so each typed field must be masked before it is drawn.

## Stage 3: a front door and something to run

1. Rewrite the README to about 120 lines. The current one says the database holds "part of 2025", when it holds
   2025-01-01 to 2026-12-20, and it keeps four dated notes about its own old wording. Proposed order:
   - what it is, in two sentences, with the Spanish summary
   - a screenshot of `/metricas` and one of a dossier
   - figures with their date: 1,684,100 grants, 23,820 contracts, both ledgers to 2026-12-20
   - the problem: a public API with six ways of answering wrong, most of them with status 200
   - a diagram of the path from source to page
   - how to run the sample
   - what it does not do
   - how it was built
2. State the limits where people will look. The chat got 5 of 25 right on its last blind set, counting retries
   (`inedito4`), and the award-route labels were written by a model and have had no human check (O-5). Saying so fits
   the project's own rule about coverage.
3. Say how it was built. 713 of the 1,078 commits carry a Claude trailer and GitHub lists Claude as a contributor, so
   visitors will notice. A short section on the specs, the frozen migrations, the mutation checks and the review before
   each merge turns that into a reason to read on.
4. A sample anyone can run. The demo needs a database dump that is not published. Add one command that starts
   Postgres, loads the fixtures already in `tests/fixtures/` through the real pipeline with no network, and opens the
   web. The BDD tests already feed fixtures through the client this way. Label the sample as partly fabricated. It needs
   a short design first.
5. `docs/README.md`, one page: what to read in 15 minutes, and what the specs, the plans and the log are. Correct the
   header of `PROGRESS.md`, which gives its size as 540 KB when it is 1.03 MB.
6. `CONTRIBUTING.md`, one page: setup, the smoke layer, and the tests that guard documentation.
7. Record the demo (60 to 90 seconds) and tag `v0.1.0` with release notes.

Before any public address: security headers, a container that does not run as root (`despliegue/Dockerfile`), images
pinned by digest, and the open question of a single query exhausting the database's memory (O-14).

## Stage 4: check it as a stranger

On a machine or account without this setup, clone the public URL and follow only the README. Time it. Run the smoke layer
with Docker stopped. Ask one person who has not seen the project to say what it does after two minutes on the page.

## Stage 5: code clean-up, after sharing

In this order, one pull request each, with no behaviour change mixed in:

1. Split `db/concesiones_versionadas.py` (1,982 lines) into the store, the quarantine and the annual reconciliation. Start with the
   reconciliation: about 380 lines used by one command.
2. Move `Cuota` from `db/entidades.py` to `dominio/`, share the two exceptions and two guards that `entidades`,
   `convocantes` and `organos` each define, and delete the unused `_concesiones_vigentes` in `entidades.py`.
3. Break up the long functions: `recorrer_dia` (178 lines), `_proyectar_sin_transaccion` (175) and
   `proyectar_ventana` (174). Type the `conn` parameters mypy skips today.
4. Tests: one `EspiaSQL` in place of its copies, one `ConexionQueNoSeCierra` in place of eight, then split
   `tests/comandos/test_proyeccion.py` (5,091 lines).
5. Shorten comments, file by file, starting with the ones the README links to. In `src/` there are 0.66 lines of comment
   and docstring for each line of code, and the house rule already asks for less.

## What to leave alone

- The migrations. They are frozen, and their comments stay.
- The folder name `docs/superpowers/`, for the reason in decision 5.
- The size of the test suite. Exact duplicates are 314 lines out of 90,128.
- The git history.

## What to show people

- `red/cliente.py`, `_traer_cuerpo`: why status 200 is not trusted. The best subject for a post, because anyone who has
  used a public API will recognise it.
- `despliegue/roles_demo.sql`: the model's SQL runs as a database role that cannot read the real tables.
- `db/volcados.py`, `cambiar` and `reparar`: swapping a database by renaming it, with an undo for each point of failure.
- `comandos/conciliacion.py`, `Celda`: a figure that cannot be built without its denominator.
- `tests/guardas/test_capas.py` with `tests/apoyo/mutar.py`: architecture rules that run as tests, and tests that are
  themselves tested.

Lead the post with the data and the unreliable API. The chat should come last, with its score.

## Done when

- A stranger goes from clone to a working page with the README alone.
- No page prints a view name, an internal code or an unformatted amount.
- The smoke layer passes with Docker stopped, and `--help` works on all 23 commands without a database.
- Every figure in the README has a date, and every limit above is stated there.
