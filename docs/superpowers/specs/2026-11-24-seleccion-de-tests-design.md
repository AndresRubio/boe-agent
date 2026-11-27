# Running the tests a change can reach (2026-11-24)

The owner asked for a way to run only the tests a change can affect, after reading a post on
the `e2e` framework's Filters API. That API asks a small model, per test, whether a diff can
affect it. This unit builds the same selection without a model: it reads the import graph,
so it gives the same answer every time and nothing leaves the machine. It serves the local
ladder of [`pruebas.md`](pruebas.md). CI keeps running the whole suite on every pull request
and every push to `main`, and the finish-line rule stays: only a full run backs a claim that
the suite passes.

Until now `pruebas.md` said the selection "is a convention and carries no tooling", and
it ruled out pytest-testmon for the price of a dev dependency and its per-clone state. This
tool needs neither: it is a module of `tests/apoyo/` on the standard library, and it keeps
no state between runs.

## What it does

`uv run python -m tests.apoyo.seleccion [BASE] [-- PYTEST_ARGS]` takes the change, picks
the test files, prints why on stderr, and runs pytest on them. `--lista` prints the files
and runs nothing. `BASE` defaults to `main`.

The change is what `pruebas.md` already calls the change: the diff against the merge-base
with `BASE`, plus the working tree (staged, unstaged and untracked files). Deleted files count.

The answer is one of two:

1. Everything, when a changed path is one the graph cannot follow (`pyproject.toml`,
   `uv.lock`, `tests/fixtures/`), or when it is in no area the tool knows (`scripts/`,
   `docker-compose.yml`, `.gitignore`), or when a `.py` of `src/` or `tests/` is not valid
   Python or not UTF-8, as a half-written file is. An unknown file is never a reason to run less.
2. Some files: the doc guards (`tests/guardas/` and
   `tests/apoyo/test_puntos_de_entrada.py`, the set `pruebas.md` gives a docs-only change:
   253 tests in about 8 s on 2026-11-25), every changed test file that still exists, and
   every test file whose dependencies reach a changed file.

The areas it knows: `src/boe_agent/` and `tests/`, which it follows through the graph, and
the areas with no Python that a test reaches only by writing their path: prose (`docs/`,
`*.md` outside `src/` and `tests/`, `LICENSE`, `NOTICE`), what `test_comprobaciones.py` pins
(`.github/`, `.githooks/`, `.python-version`), `migraciones/` and `despliegue/`.

`pruebas.md` sends eight paths to the full suite. The tool keeps three of them as
"everything" and follows the other five, because the graph sees who reaches them. Every test
reaches `tests/conftest.py`, and through `db/migraciones.py` the path `migraciones`, so a
change to either still runs every test. `tests/apoyo/` is imported by name. The data under
`src/boe_agent/datos/` is loaded as `resources.files("boe_agent.datos")`, a module name in a
string. The root suite's tests that read `despliegue/` write its path (a read of the tests on
2026-11-24; no test checks it). The fixtures are the
exception: tests reach them as `Path(__file__).parents[1] / "fixtures"`, a path the tool
cannot anchor at the root. `despliegue/aws/` is also another uv project with its own suite,
so a change there makes the tool print that suite's command after its count.

## What a test file depends on

A test file depends on every file it reaches by following these edges, from the test file
and from each `conftest.py` in its directory and the directories above:

- Imports, wherever they sit in the file (function bodies too), with relative imports
  resolved. `tests/apoyo/importaciones.py` already does this for the layer guards, and this
  tool reuses it. Each prefix of a name stands for its `.py` and its `__init__.py`, whether
  they exist or not, so `from boe_agent.red.cliente import Cliente` reaches `red/cliente.py`,
  and a deleted module still reaches whoever imports it.
- Parent packages. Importing `boe_agent.web.app` runs `boe_agent/__init__.py` and
  `boe_agent/web/__init__.py` first, so a module reaches every `__init__.py` above it.
- Module names in strings. Tests start commands as `python -m boe_agent.comandos.X`, and monkeypatch targets name modules as strings
  (`"boe_agent.red.cliente.time.sleep"`). A string that starts with `boe_agent.` or `tests.`
  resolves like an import.
- Paths in strings. Some tests read source or docs by path, as
  `RAIZ / "src" / "boe_agent" / "dominio" / "tipo_entidad.py"`. The tool joins the string
  pieces of such a `/` chain, and of a plain string holding `/`, and keeps the result when its
  first piece names something at the repository root. The test then depends on that path and
  everything under it. A pattern such as `anuncios/*.xml` is cut at its first wildcard.
  Docstrings count for neither names nor paths.

A changed file that is not Python stands for its directory's package: a template in
`src/boe_agent/web/plantillas/` reaches what `boe_agent/web/__init__.py` reaches, that is,
every test that imports anything under `boe_agent.web`. Under `tests/`, a changed file that
is not Python (the `.feature` files of `tests/bdd/features/`) selects every test file under
the same top-level test folder. One sitting directly in `tests/`, such as a `tests/README.md`,
has no such folder and runs the full suite.

The tool selects whole files, never single tests. A selected file runs with the default
markers, so its `db` tests run too: that is the blind spot of the smoke layer this closes.

## What it cannot see

A dependency that is none of the edges above stays invisible: a path built from a variable,
a path given as separate arguments (`Path("src", "boe_agent")`, a form no test used on
2026-11-24), a module loaded by a name assembled at run time, or data a test reads from the
database that another module wrote. A change to `.python-version` runs only the doc guards,
as `pruebas.md` already says for it, though a new interpreter can break any test. The doc guards always run, and the three "everything" paths cover the
configuration and the fixtures, which is where those dependencies live today. The finish-line
run and CI catch the rest, as they did before.

It also picks more than a test needs. The edges are static, so a module reaches every test of
whatever imports it, used or not. A test whose code holds a small fake tree as strings
(`test_dependencias.py`, `test_seleccion.py`) depends on every module and path those strings
name; those files take about a second.

## How it is checked

- Unit tests on a small tree written into `tmp_path`: each edge, each rule, and the git side
  against a throwaway repository.
- One test on the real tree: for each test file, a change to any file it reaches, or to a
  path under a prefix it reaches, selects it, unless that change runs the full suite. It
  takes its expected answers from the same graph, so it checks the rules of `decidir` and
  not the graph; the cross-check below covers the graph.
- A mutation per rule with `tests.apoyo.mutar --lote`: each must turn a test red.
- A one-off cross-check against Python itself: for each test file, the modules that
  collecting it really imports must be a subset of what the tool says it reaches.
- A replay of the last 60 first-parent commits on `main`, and a pick for each module of
  `src/boe_agent/` alone: how many tests the tool would have run against the whole suite.

The results of the last three are in `PROGRESS.md` §120. The scripts that produced them,
and the batch of mutations, are in [`2026-11-24-seleccion-de-tests/`](2026-11-24-seleccion-de-tests/),
each with its command line.

## Decisions

All reversible: the tool is a test helper, nothing reads its output but a person or an agent.

- Whole files rather than single tests, because the import graph knows files.
- No model. A model would see the code, cost a call per test, and could answer differently
  on the same diff.
- CI unchanged. The full run there is the backstop that lets the local run skip.
