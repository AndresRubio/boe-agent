# The AWS demo's web log in CloudWatch, with a switch: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the `web` container of the AWS demo sends its log to the CloudWatch Logs group `/boe-demo/web`, and the owner turns that on and off from the Mac with `demo.sh cloudwatch si|no`.

**Architecture:** Pulumi adds the log group, a write policy on the instance role and five saved Logs Insights queries. On the instance, a new wrapper `despliegue/aws/compose.sh` becomes the only `docker compose` command: it reads the switch file `/opt/boe-demo/cloudwatch` and adds a third compose file, `despliegue/compose.cloudwatch.yml`, which gives `web` Docker's `awslogs` driver in non-blocking mode. The boot script, `demo.sh` and the runbook all call the wrapper. Spec: [`2026-10-29-registro-cloudwatch-design.md`](../specs/2026-10-29-registro-cloudwatch-design.md), approved by the owner 2026-10-29.

**Tech Stack:** Pulumi 3.268 with pulumi-aws 7.50 (Python, the `despliegue/aws` uv project), Docker Compose files, bash, pytest with Pulumi mocks and fake commands on `PATH`.

## Global Constraints

- Work in the worktree `.claude/worktrees/cloudwatch`, branch `cloudwatch`. Never on `main`. Commit by explicit path, never `git add -A` or `git add .`.
- Git identity `AndresRubio <2109109+AndresRubio@users.noreply.github.com>`. Commit messages in Spanish. **No attribution trailer** (no `Co-Authored-By` line) in any commit.
- No AWS call of any kind, and no `pulumi preview` or `pulumi up`: they need the owner's credentials and are the owner's steps (end of this plan). Nothing here sends a request to BDNS or BOE, and nothing touches 5433.
- `despliegue/aws/` is its own uv project with its own suite. Run its tests from the worktree root as one plain command: `uv run --project despliegue/aws pytest despliegue/aws/tests/<file> -q`. The whole suite: `uv run --project despliegue/aws pytest despliegue/aws/tests -q` (89 tests, about 25 s, before this unit). Docker and the local `ubuntu:latest` image are present, so nothing skips; if `-rs` reports a skip, say so in the task report.
- Mutation checks run with the root's helper against the AWS project's Python, from the worktree root: `uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws FICHERO VIEJO NUEVO --objetivo NOMBRE_DE_LA_PRUEBA -- tests/<file> -q`. `FICHERO` is relative to `despliegue/aws` (so `../compose.aws.yml` for a compose file). Exit 0 means caught, 1 means it survived (a defect in the test: fix the test), 2 means the check proved nothing (fix the command). The helper restores the file byte for byte. Record each result for the PROGRESS section.
- `uv run ruff check` from the root covers `despliegue/aws/*.py` and its tests. Root `mypy` does not cover them. The pre-commit hook runs both.
- Names in Spanish, as the surrounding code. Comments say why, in the files' own style (`# Por qué …`).
- Every compose call on the instance goes through `compose.sh`. A `docker compose … up` with a different set of files would recreate `web` with other log settings (spec §5).
- The group name `/boe-demo/web` lives in `infra.GRUPO_REGISTRO` and in `compose.cloudwatch.yml`; a test ties the two.
- Prose written into the repo follows the humanizer rules of AGENTS.md: lead with the point, no dashes joining clauses, no contrasts against claims nobody made, no decorative bold.
- Never reuse a measured number from memory: the figures here (16.2 MB a month, 224.9 s, 89 tests) come from the spec, `hechos-medidos.md` and the baseline run on 2026-10-30.

## File structure

| File | Change | Responsibility |
|---|---|---|
| `despliegue/aws/infra.py` | modify | the log group, its write policy, the five saved queries, the `grupoRegistro` output |
| `despliegue/aws/tests/conftest.py` | modify | the mock gives the log group a real-looking ARN; the monitor records dependencies; `declarar` also returns the resolved outputs |
| `despliegue/aws/tests/test_infra.py` | modify | the new resources, the policy, the queries, the dependency, the outputs |
| `despliegue/compose.cloudwatch.yml` | create | `web`'s `awslogs` block, the third override |
| `despliegue/compose.aws.yml` | modify | `json-file` rotation, 10 MB × 5, on `db`, `ollama` and `web` |
| `despliegue/aws/tests/test_compose.py` | modify | both merges, the rotation, the `awslogs` block, the missing region |
| `despliegue/aws/compose.sh` | create, mode 755 | the one `docker compose` command on the instance; reads the switch |
| `despliegue/aws/tests/test_compose_sh.py` | create | the wrapper against a fake `docker` |
| `despliegue/aws/arranque.sh.plantilla` | modify | writes the switch, puts the region in `claves.env`, calls `compose.sh` |
| `despliegue/aws/tests/test_arranque.py` | modify | static checks: compose only through the wrapper, the switch before the first call |
| `despliegue/aws/tests/test_arranque_en_ubuntu.py` | modify | the fake clone carries `compose.sh`; the switch and the region checked for real |
| `despliegue/aws/demo.sh` | modify | `registro` through the wrapper, `eventos`, `cloudwatch si\|no`, `estado` with the switch and the driver |
| `despliegue/aws/tests/test_scripts.py` | modify | the `nube` fixture rework and the new subcommands |
| `despliegue/aws/LEEME.md`, `despliegue/LEEME.md` | modify | the runbook: `$C`, the resource count, the switch, the teardown check |
| `PROGRESS.md`, `docs/superpowers/specs/estado-actual.md`, `docs/superpowers/specs/pendientes.md`, `docs/superpowers/specs/2026-10-20-registro-design.md` | modify | the unit's record and the state |

---

### Task 1: Pulumi declares the log group, its write policy and the saved queries

**Files:**
- Modify: `despliegue/aws/infra.py` (constants after `PLANTILLA`, ~line 31; a new function after `politica_lectura`, ~line 82; `crear`, lines 95–163; the module docstring, lines 1–7)
- Modify: `despliegue/aws/tests/conftest.py` (the whole `Mocks`, `Monitor`, `declarar` and fixtures)
- Test: `despliegue/aws/tests/test_infra.py`

**Interfaces:**
- Produces: `infra.GRUPO_REGISTRO: str = "/boe-demo/web"` (Task 2 ties `compose.cloudwatch.yml` to it); `infra.RETENCION_REGISTRO_DIAS = 90`; `infra.CONSULTAS: dict[str, str]`; `infra.politica_escritura(arn_grupo: str) -> str`; `crear` returns `{"idInstancia", "bucket", "grupoRegistro"}` and `__main__.py` exports each key unchanged, so the stack gains the output `grupoRegistro` (Task 5's `eventos` reads it).
- Produces in conftest: fixtures `recursos` (unchanged shape), `salidas` (new: the resolved outputs of `crear`), `recursos_estado` (unchanged shape); `MOCKS.dependencias[(tipo, nombre)] -> list[str]` of URNs.

- [ ] **Step 1: Rework the conftest**

In `despliegue/aws/tests/conftest.py`, extend the docstring's first paragraph with: "`salidas`, las salidas de `infra.crear` ya resueltas; `MOCKS.dependencias`, de qué recursos depende cada uno (por URN)." Then:

In `Mocks.__init__`, after `self.opciones = {}`, add:

```python
        #: Por `(tipo, nombre)`, las URN de los recursos de los que depende.
        self.dependencias = {}
```

In `Mocks.new_resource`, after the bucket branch and before `return`, add:

```python
        if args.typ == "aws:cloudwatch/logGroup:LogGroup":
            # Como lo da el proveedor: sin el `:*` que añade la API (diseño
            # 2026-10-29-registro-cloudwatch §1.4).
            estado["arn"] = f"arn:aws:logs:eu-west-1:123456789012:log-group:{estado['name']}"
```

In `Monitor.RegisterResource`, before `return`, add (a separate dict: `test_estado.py` compares `opciones` entries whole):

```python
        self.mocks.dependencias[(request.type, request.name)] = list(request.dependencies)
```

Replace `declarar` and the three fixtures with:

```python
def declarar(crear) -> tuple[dict, dict]:
    """Llama a `crear` con los mocks, espera sus salidas y devuelve lo que registró, y sólo
    eso, por `(tipo, nombre)`, junto con las salidas ya resueltas: las dos pilas comparten
    los mocks."""
    antes = len(MOCKS.registrados)
    resueltas: dict = {}

    @pulumi.runtime.test
    def esperar():
        return pulumi.Output.all(**crear()).apply(resueltas.update)

    esperar()
    return {(r.typ, r.name): r.inputs for r in MOCKS.registrados[antes:]}, resueltas


# (the `ajustes` fixture stays here, exactly as it is)


@pytest.fixture(scope="session")
def declarada(ajustes):
    import infra

    return declarar(lambda: infra.crear(ajustes, "eu-west-1"))


@pytest.fixture(scope="session")
def recursos(declarada):
    return declarada[0]


@pytest.fixture(scope="session")
def salidas(declarada):
    return declarada[1]


@pytest.fixture(scope="session")
def recursos_estado():
    import bucket_estado

    return declarar(bucket_estado.crear)[0]
```

Checked on 2026-10-30 with pulumi 3.268: `Output.all(**kwargs)` resolves to a dict, and the mock monitor's `request.dependencies` lists the URNs of `depends_on`, such as `urn:pulumi:stack::project::pulumi:pulumi:Stack$aws:iam/rolePolicy:RolePolicy::escritura-registro`.

- [ ] **Step 2: Run the AWS suite to check the rework broke nothing**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_infra.py despliegue/aws/tests/test_estado.py -q`
Expected: all pass (the fixtures keep their shapes).

- [ ] **Step 3: Write the failing tests**

In `despliegue/aws/tests/test_infra.py`, add after `PRESUPUESTO`:

```python
REGISTRO = ("aws:cloudwatch/logGroup:LogGroup", "web")
ESCRITURA = ("aws:iam/rolePolicy:RolePolicy", "escritura-registro")
CONSULTA = "aws:cloudwatch/queryDefinition:QueryDefinition"
#: El ARN que los mocks dan al grupo del registro (conftest), sin `:*`.
ARN_REGISTRO = "arn:aws:logs:eu-west-1:123456789012:log-group:/boe-demo/web"
```

Replace `test_declara_exactamente_los_recursos_del_diseno` with:

```python
def test_declara_exactamente_los_recursos_del_diseno(recursos):
    assert sorted(recursos) == sorted([
        BUCKET, BLOQUEO,
        ("aws:s3/bucketObjectv2:BucketObjectv2", "codigo"),
        ("aws:s3/bucketObjectv2:BucketObjectv2", "volcado"),
        ROL, ANEXO, POLITICA, PERFIL, GRUPO, INSTANCIA, PRESUPUESTO,
        REGISTRO, ESCRITURA,
        *[(CONSULTA, f"consulta-{c}")
          for c in ("preguntas", "peticiones", "errores", "rechazos", "arranques")]])
```

Add at the end of the file:

```python
def test_el_registro_de_la_web_guarda_90_dias_y_se_va_con_la_pila(recursos):
    # Sin `skipDestroy`, sin clave de KMS propia y en la clase Standard: `pulumi destroy` lo
    # borra con lo demás (diseño 2026-10-29-registro-cloudwatch DC-4).
    assert recursos[REGISTRO] == {"name": "/boe-demo/web", "retentionInDays": 90}
    assert infra.GRUPO_REGISTRO == "/boe-demo/web"


def test_el_rol_solo_crea_flujos_y_escribe_lineas_en_el_registro(recursos):
    politica = json.loads(recursos[ESCRITURA]["policy"])
    # Sin logs:CreateLogGroup: el grupo lo crea Pulumi y Docker no lo pide.
    assert politica["Statement"] == [{
        "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": f"{ARN_REGISTRO}:*"}]
    assert recursos[ESCRITURA]["role"] == "instancia-id"


@pytest.mark.parametrize(("clave", "filtro"), [
    ("preguntas", 'filter evento = "chat.pregunta"'),
    ("peticiones", 'filter evento = "web.peticion"'),
    ("errores", 'filter level = "ERROR"'),
    ("rechazos", 'filter evento = "chat.rechazo"'),
    ("arranques", 'filter evento = "web.listo"'),
])
def test_cada_consulta_guardada_lee_el_registro_y_su_evento(recursos, clave, filtro):
    consulta = recursos[(CONSULTA, f"consulta-{clave}")]
    # `boe-demo/` hace una carpeta en la consola.
    assert consulta["name"] == f"boe-demo/{clave}"
    assert consulta["logGroupNames"] == ["/boe-demo/web"]
    assert filtro in consulta["queryString"]


def test_arranques_no_pide_la_lista_periodo(recursos):
    # Logs Insights parte una lista JSON en `periodo.0`, `periodo.1`: no daría una columna.
    assert "periodo" not in recursos[(CONSULTA, "consulta-arranques")]["queryString"]


def test_la_instancia_espera_a_sus_objetos_y_a_los_permisos_del_rol(recursos):
    # El de escribir el registro también: así las líneas del primer arranque llegan desde el
    # principio y no tras los reintentos de Docker.
    nombres = {urn.rsplit("::", 1)[1] for urn in MOCKS.dependencias[INSTANCIA]}
    assert {"codigo", "volcado", "ssm", "lectura-bucket", "escritura-registro"} <= nombres


def test_las_salidas_dicen_la_instancia_el_bucket_y_el_grupo_del_registro(salidas):
    assert salidas == {"idInstancia": "demo-id", "bucket": "boe-demo-prueba",
                       "grupoRegistro": "/boe-demo/web"}
```

- [ ] **Step 4: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_infra.py -q`
Expected: FAIL. The resource list misses the new ones, `KeyError` on `REGISTRO`, `ESCRITURA` and the queries, `AttributeError: module 'infra' has no attribute 'GRUPO_REGISTRO'`, the dependency test misses `escritura-registro`, and `salidas` lacks `grupoRegistro`.

- [ ] **Step 5: Implement in `infra.py`**

Module docstring, lines 1–4: replace the first sentence so it reads:

```python
"""Los recursos de la demo en AWS (diseño 2026-10-13-demo-aws §3): un bucket
privado con el código y el volcado, un rol que sólo lee ese bucket, habla con
SSM y escribe el registro de la web, un grupo de seguridad sin ninguna entrada, la
instancia, un presupuesto con avisos y el grupo de CloudWatch Logs del registro con
sus consultas guardadas (diseño 2026-10-29-registro-cloudwatch §4). `crear` los
declara; `__main__.py` le pasa la configuración.
```

(the second paragraph, "Por qué una función…", stays.)

After `PLANTILLA = …` add:

```python
#: El grupo de CloudWatch Logs del registro de la web. `despliegue/compose.cloudwatch.yml`
#: lo repite, y `tests/test_compose.py` ata los dos.
GRUPO_REGISTRO = "/boe-demo/web"
RETENCION_REGISTRO_DIAS = 90
#: Las consultas guardadas de Logs Insights, por su nombre tras `boe-demo/`, que la consola
#: enseña como una carpeta. El panel de la demo del diseño 2026-10-20-registro §4. Por qué
#: `arranques` no pide `periodo`: es una lista, y Logs Insights la parte en `periodo.0`,
#: `periodo.1`.
CONSULTAS = {
    "preguntas": (
        "fields @timestamp, resultado, segundos, intento\n"
        '| filter evento = "chat.pregunta"\n'
        "| stats count(*) as preguntas, pct(segundos, 50) as p50,"
        " pct(segundos, 95) as p95 by resultado, bin(1d)"),
    "peticiones": (
        'filter evento = "web.peticion"\n'
        "| stats count(*) as peticiones, pct(ms, 95) as p95_ms by ruta, estado"),
    "errores": (
        "fields @timestamp, evento, ruta, estado, excepcion\n"
        '| filter level = "ERROR"\n'
        "| sort @timestamp desc"),
    "rechazos": (
        'filter evento = "chat.rechazo"\n'
        "| stats count(*) as rechazos by motivo, bin(1h)"),
    "arranques": (
        "fields @timestamp, modelo, huella, prompt_en_el_modelo\n"
        '| filter evento = "web.listo"\n'
        "| sort @timestamp desc"),
}
```

After `politica_lectura` add:

```python
def politica_escritura(arn_grupo: str) -> str:
    """La política en línea que deja a Docker escribir el registro de la web: crear los
    flujos del grupo y poner sus líneas, nada más. Por qué `:*`: el proveedor da el ARN
    del grupo sin él, y los flujos cuelgan de ahí."""
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": f"{arn_grupo}:*",
        }],
    })
```

In `crear`, replace the docstring with:

```python
    """Declara los recursos y devuelve las salidas `idInstancia`, `bucket` y
    `grupoRegistro`.

    Por qué la instancia depende de los dos objetos y de los permisos del rol: su
    primer arranque descarga los objetos con ese rol, y sin ellos fallaría al primer
    paso; y con el de escribir el registro, las líneas del primer arranque llegan desde
    el principio y no tras los reintentos de Docker."""
```

After `perfil = aws.iam.InstanceProfile(…)` add:

```python
    # Sin `skip_destroy`: `pulumi destroy` se lo lleva con lo demás. Sin clave de KMS:
    # CloudWatch Logs cifra siempre lo guardado.
    registro = aws.cloudwatch.LogGroup(
        "web", name=GRUPO_REGISTRO, retention_in_days=RETENCION_REGISTRO_DIAS)
    escritura = aws.iam.RolePolicy(
        "escritura-registro", role=rol.id, policy=registro.arn.apply(politica_escritura))
    for clave, consulta in CONSULTAS.items():
        aws.cloudwatch.QueryDefinition(
            f"consulta-{clave}", name=f"boe-demo/{clave}", log_group_names=[registro.name],
            query_string=consulta)
```

In the instance's `opts`, change `depends_on=[codigo, volcado, anexo, lectura]` to `depends_on=[codigo, volcado, anexo, lectura, escritura]`.

Change the `return` to:

```python
    return {"idInstancia": instancia.id, "bucket": bucket.bucket,
            "grupoRegistro": registro.name}
```

- [ ] **Step 6: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests -q`
Expected: PASS, the whole AWS suite: 99 tests (the 89 of the baseline plus 10 new ones, five of them the parametrized query test).

- [ ] **Step 7: Mutation checks**

Run each from the worktree root; each must print `atrapada` and exit 0:

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py '["logs:CreateLogStream", "logs:PutLogEvents"]' '["logs:CreateLogStream", "logs:PutLogEvents", "logs:CreateLogGroup"]' --objetivo test_el_rol_solo_crea_flujos -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py '"Resource": f"{arn_grupo}:*"' '"Resource": arn_grupo' --objetivo test_el_rol_solo_crea_flujos -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py 'retention_in_days=RETENCION_REGISTRO_DIAS)' 'retention_in_days=RETENCION_REGISTRO_DIAS, skip_destroy=True)' --objetivo test_el_registro_de_la_web_guarda -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py 'lectura, escritura]' 'lectura]' --objetivo test_la_instancia_espera -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py '"grupoRegistro": registro.name' '"grupo": registro.name' --objetivo test_las_salidas -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py "'| filter evento = \"web.listo\"\\n'" "'| filter evento = \"web.inicio\"\\n'" --objetivo test_cada_consulta_guardada -- tests/test_infra.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws infra.py 'log_group_names=[registro.name]' 'log_group_names=["/boe-demo/otro"]' --objetivo test_cada_consulta_guardada -- tests/test_infra.py -q
```

The sixth one's quoting: `VIEJO` must match the source text `'| filter evento = "web.listo"\n'` exactly, with the backslash and `n` as two characters. If the helper says the text appears 0 times, print the line with `grep -n 'web.listo' despliegue/aws/infra.py` and fix the quoting; do not change the code to fit.

- [ ] **Step 8: Lint and commit**

```bash
uv run ruff check
git add despliegue/aws/infra.py despliegue/aws/tests/conftest.py despliegue/aws/tests/test_infra.py
git commit -m "infra: el grupo del registro de la web, su permiso de escritura y cinco consultas guardadas"
```

---

### Task 2: the compose files rotate every log and add the `awslogs` override

**Files:**
- Create: `despliegue/compose.cloudwatch.yml`
- Modify: `despliegue/compose.aws.yml` (header comment, lines 1–5; `db`, `ollama` and `web` blocks)
- Test: `despliegue/aws/tests/test_compose.py`

**Interfaces:**
- Consumes: `infra.GRUPO_REGISTRO` (Task 1).
- Produces: the file `despliegue/compose.cloudwatch.yml`, which Task 3's wrapper adds with `-f despliegue/compose.cloudwatch.yml`; the variable `BOE_DEMO_REGION`, which Task 4's boot script writes into `claves.env`.

- [ ] **Step 1: Write the failing tests**

In `despliegue/aws/tests/test_compose.py`, change the module docstring's first sentence to: "La composición de la demo en AWS: el fichero base más `compose.aws.yml`, con y sin `compose.cloudwatch.yml` (diseño 2026-10-13-demo-aws §4, §9; diseño 2026-10-29-registro-cloudwatch §5, §8)." Then replace the `servicios` fixture with:

```python
#: El registro de Docker rotado: 5 ficheros de 10 MB por contenedor (DC-6).
ROTADO = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "5"}}


def componer(entorno: Path, *ficheros: str) -> subprocess.CompletedProcess:
    """`docker compose config` sobre el fichero base, `compose.aws.yml` y `ficheros`."""
    rutas = ["docker-compose.demo.yml", "compose.aws.yml", *ficheros]
    return subprocess.run(
        ["docker", "compose", "--env-file", str(entorno),
         *[a for f in rutas for a in ("-f", str(DESPLIEGUE / f))], "config", "--format", "json"],
        capture_output=True, text=True)


@pytest.fixture(scope="module")
def claves(tmp_path_factory):
    entorno = tmp_path_factory.mktemp("compose") / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\nBOE_DEMO_REGION=eu-west-1\n")
    return entorno


@pytest.fixture(scope="module", params=["sin_cloudwatch", "con_cloudwatch"])
def servicios(request, claves):
    """Las dos fusiones que corre la instancia: lo de abajo vale en las dos."""
    extra = ("compose.cloudwatch.yml",) if request.param == "con_cloudwatch" else ()
    r = componer(claves, *extra)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["services"]
```

Every existing test keeps using `servicios` and now runs on both merges. Add at the end of the file:

```python
def test_sin_cloudwatch_los_tres_rotan_su_registro(claves):
    r = componer(claves)
    assert r.returncode == 0, r.stderr
    assert {n: s.get("logging") for n, s in json.loads(r.stdout)["services"].items()} == {
        "db": ROTADO, "ollama": ROTADO, "web": ROTADO}


def test_con_cloudwatch_la_web_escribe_en_el_grupo_y_las_otras_rotan(claves):
    r = componer(claves, "compose.cloudwatch.yml")
    assert r.returncode == 0, r.stderr
    servicios = json.loads(r.stdout)["services"]
    # Con otro driver, Compose no funde las opciones de compose.aws.yml: llegan sólo estas.
    assert servicios["web"]["logging"] == {"driver": "awslogs", "options": {
        "awslogs-group": infra.GRUPO_REGISTRO, "awslogs-region": "eu-west-1",
        "mode": "non-blocking", "max-buffer-size": "1m"}}
    assert servicios["db"]["logging"] == ROTADO
    assert servicios["ollama"]["logging"] == ROTADO


def test_con_cloudwatch_y_sin_region_compose_se_niega_y_la_nombra(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\n")
    r = componer(entorno, "compose.cloudwatch.yml")
    assert r.returncode != 0
    assert "falta BOE_DEMO_REGION en claves.env" in r.stderr


def test_sin_cloudwatch_la_region_no_hace_falta(tmp_path):
    entorno = tmp_path / "claves.env"
    entorno.write_text(f"BOE_DEMO_MODELO={infra.MODELO}\n")
    r = componer(entorno)
    assert r.returncode == 0, r.stderr
```

- [ ] **Step 2: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_compose.py -q`
Expected: FAIL. Every `con_cloudwatch` case errors because the file does not exist, and the rotation test finds `logging` missing.

- [ ] **Step 3: Create `despliegue/compose.cloudwatch.yml`**

```yaml
# El registro de la web en CloudWatch Logs (diseño 2026-10-29-registro-cloudwatch §5).
# despliegue/aws/compose.sh lo añade detrás de compose.aws.yml cuando el interruptor
# (/opt/boe-demo/cloudwatch) dice si. Con otro driver, Compose no funde las opciones: el
# `logging` de web es éste entero. El grupo es infra.GRUPO_REGISTRO (tests/test_compose.py).
# Por qué la región escrita: sin ella Docker la pregunta al servicio de metadatos, y si eso
# falla la web no arranca. Por qué non-blocking: con el modo por defecto la web esperaría a
# CloudWatch en cada línea y no arrancaría si no puede crear su flujo; así, con el búfer
# lleno, las líneas se pierden y la web sigue contestando.
services:
  web:
    logging:
      driver: awslogs
      options:
        awslogs-group: /boe-demo/web
        awslogs-region: ${BOE_DEMO_REGION:?falta BOE_DEMO_REGION en claves.env}
        mode: non-blocking
        max-buffer-size: 1m
```

- [ ] **Step 4: Modify `despliegue/compose.aws.yml`**

Replace the header's first two lines with:

```yaml
# La demo en AWS (diseño 2026-10-13-demo-aws §4): se aplica encima de
# docker-compose.demo.yml. En la instancia lo hace despliegue/aws/compose.sh, que añade
# compose.cloudwatch.yml detrás si el interruptor del registro lo pide.
```

(the following lines, "Añade el Ollama…", stay.) In `db`, after `restart: unless-stopped`, add:

```yaml
    # Docker no rota su registro por defecto: 5 ficheros de 10 MB por contenedor (diseño
    # 2026-10-29-registro-cloudwatch DC-6). compose.cloudwatch.yml cambia el de web.
    logging: &rotado
      driver: json-file
      options:
        max-size: 10m
        max-file: "5"
```

In `ollama`, after `image: ollama/ollama:0.35.1`, add `    logging: *rotado`. In `web`, right after the `  web:` line, add `    logging: *rotado`.

Checked 2026-10-30 with Docker Compose v5.6.0: the anchor renders as the full block on all three, and with the third file `web` gets only the four `awslogs` options.

- [ ] **Step 5: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_compose.py -q`
Expected: PASS (the old checks twice, plus the four new tests).

- [ ] **Step 6: Mutation checks**

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws ../compose.cloudwatch.yml 'mode: non-blocking' 'mode: blocking' --objetivo test_con_cloudwatch_la_web -- tests/test_compose.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws ../compose.cloudwatch.yml 'awslogs-group: /boe-demo/web' 'awslogs-group: /boe-demo/otro' --objetivo test_con_cloudwatch_la_web -- tests/test_compose.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws ../compose.cloudwatch.yml '${BOE_DEMO_REGION:?falta BOE_DEMO_REGION en claves.env}' '${BOE_DEMO_REGION:-eu-west-1}' --objetivo test_con_cloudwatch_y_sin_region -- tests/test_compose.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws ../compose.aws.yml 'max-file: "5"' 'max-file: "3"' --objetivo test_sin_cloudwatch_los_tres -- tests/test_compose.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws ../compose.aws.yml $'  web:\n    logging: *rotado\n' $'  web:\n' --objetivo test_sin_cloudwatch_los_tres -- tests/test_compose.py -q
```

- [ ] **Step 7: Commit**

```bash
git add despliegue/compose.cloudwatch.yml despliegue/compose.aws.yml despliegue/aws/tests/test_compose.py
git commit -m "compose: registro rotado en los tres servicios y el awslogs de la web en su propio fichero"
```

---

### Task 3: `compose.sh`, the one compose command on the instance

**Files:**
- Create: `despliegue/aws/compose.sh` (mode 755)
- Test: `despliegue/aws/tests/test_compose_sh.py` (new)

**Interfaces:**
- Consumes: `despliegue/compose.cloudwatch.yml` (Task 2).
- Produces: the executable `/opt/boe-demo/repo/despliegue/aws/compose.sh` on the instance, called with plain `docker compose` arguments (`compose.sh up -d web`, `compose.sh logs --tail 50 web`, `compose.sh ps -a -q web`). It reads `$BOE_DEMO_RAIZ` (default `/opt/boe-demo`) for `cloudwatch`, `claves.env` and `repo/`. The switch file holds `si` or `no` with a trailing newline; a missing file means `si`; anything else exits 2 before calling Docker. Tasks 4–6 rely on all of this.

- [ ] **Step 1: Write the failing tests**

Create `despliegue/aws/tests/test_compose_sh.py`:

```python
"""`compose.sh`, la orden de compose de la instancia (diseño 2026-10-29-registro-cloudwatch
§5, §8): qué ficheros pasa a `docker compose` según el interruptor de CloudWatch. Un
`docker` de mentira apunta su carpeta y sus argumentos, uno por línea, y una carpeta
temporal hace de /opt/boe-demo (`BOE_DEMO_RAIZ`)."""

import os
import subprocess
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parents[1]
BASE = ["-f", "despliegue/docker-compose.demo.yml", "-f", "despliegue/compose.aws.yml"]
CLOUDWATCH = ["-f", "despliegue/compose.cloudwatch.yml"]


@pytest.fixture
def instancia(tmp_path):
    """Corre `compose.sh` con `cloudwatch` según `interruptor` (None: sin fichero) y
    devuelve el proceso y lo que vio `docker` (None si no lo llamó): su carpeta y sus
    argumentos."""
    raiz = tmp_path / "boe-demo"
    (raiz / "repo").mkdir(parents=True)
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    docker = stubs / "docker"
    docker.write_text('#!/bin/bash\nprintf "%s\\n" "$PWD" "$@" >"$LLAMADAS"\n')
    docker.chmod(0o755)
    llamadas = tmp_path / "llamadas"

    def correr(*argumentos, interruptor=None):
        if interruptor is not None:
            (raiz / "cloudwatch").write_text(interruptor)
        entorno = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                   "LLAMADAS": str(llamadas), "BOE_DEMO_RAIZ": str(raiz)}
        r = subprocess.run([str(AQUI / "compose.sh"), *argumentos], capture_output=True,
                           text=True, env=entorno, timeout=30)
        vistos = llamadas.read_text().splitlines() if llamadas.exists() else None
        return r, vistos

    correr.raiz = raiz
    return correr


def test_bash_acepta_la_sintaxis():
    subprocess.run(["bash", "-n", str(AQUI / "compose.sh")], check=True)


def test_git_lo_guarda_ejecutable():
    # La instancia lo recibe en un clon del bundle, con el modo que git guardó.
    salida = subprocess.run(["git", "-C", str(AQUI), "ls-files", "-s", "compose.sh"],
                            check=True, capture_output=True, text=True).stdout
    assert salida.startswith("100755 ")


@pytest.mark.parametrize(("interruptor", "ficheros"), [
    ("si\n", BASE + CLOUDWATCH), (None, BASE + CLOUDWATCH), ("no\n", BASE)])
def test_el_interruptor_decide_los_ficheros(instancia, interruptor, ficheros):
    r, vistos = instancia("ps", interruptor=interruptor)
    assert r.returncode == 0, r.stderr
    assert Path(vistos[0]).resolve() == (instancia.raiz / "repo").resolve()
    assert vistos[1:] == ["compose", "--env-file", f"{instancia.raiz}/claves.env",
                          *ficheros, "ps"]


@pytest.mark.parametrize("interruptor", ["", "sí\n", "SI\n", "si no\n", "quiza\n"])
def test_un_interruptor_que_no_dice_si_ni_no_sale_con_2_sin_llamar_a_docker(
        instancia, interruptor):
    r, vistos = instancia("up", "-d", "web", interruptor=interruptor)
    assert r.returncode == 2
    assert "sólo vale si o no" in r.stderr
    assert vistos is None


def test_los_argumentos_llegan_tal_cual(instancia):
    r, vistos = instancia("exec", "-T", "web", "echo", "dos palabras", "", interruptor="no\n")
    assert r.returncode == 0, r.stderr
    assert vistos[-5:] == ["-T", "web", "echo", "dos palabras", ""]
```

- [ ] **Step 2: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_compose_sh.py -q`
Expected: FAIL, `compose.sh` does not exist (`bash -n` fails, `subprocess` raises `FileNotFoundError`, `git ls-files` prints nothing).

- [ ] **Step 3: Create `despliegue/aws/compose.sh`**

```bash
#!/bin/bash
# La orden `docker compose` de la demo en la instancia, la única (diseño
# 2026-10-29-registro-cloudwatch §5): la usan el arranque, demo.sh y el LEEME. Lee el
# interruptor del registro en $RAIZ/cloudwatch (si o no; sin fichero, si) y añade
# compose.cloudwatch.yml cuando dice si. Pasa sus argumentos tal cual.
# Por qué una sola orden: un `up` con otros ficheros recrearía la web con otro registro.
set -euo pipefail
# Por qué la variable: las pruebas ponen una carpeta temporal en lugar de /opt/boe-demo.
RAIZ=${BOE_DEMO_RAIZ:-/opt/boe-demo}
INTERRUPTOR=si
if [ -f "$RAIZ/cloudwatch" ]; then
  INTERRUPTOR=$(cat "$RAIZ/cloudwatch")
fi
FICHEROS=(-f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml)
case "$INTERRUPTOR" in
  si) FICHEROS+=(-f despliegue/compose.cloudwatch.yml) ;;
  no) ;;
  *)
    echo "compose.sh: $RAIZ/cloudwatch dice '$INTERRUPTOR' y sólo vale si o no" >&2
    exit 2
    ;;
esac
cd "$RAIZ/repo"
exec docker compose --env-file "$RAIZ/claves.env" "${FICHEROS[@]}" "$@"
```

Then make it executable and stage it, so git records mode 100755 (the git-mode test reads the index):

```bash
chmod 755 despliegue/aws/compose.sh
git add despliegue/aws/compose.sh
```

- [ ] **Step 4: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_compose_sh.py -q`
Expected: PASS (11 tests).

- [ ] **Step 5: Mutation checks**

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws compose.sh 'si) FICHEROS+=(-f despliegue/compose.cloudwatch.yml) ;;' 'si) ;;' --objetivo test_el_interruptor_decide -- tests/test_compose_sh.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws compose.sh 'INTERRUPTOR=si' 'INTERRUPTOR=no' --objetivo test_el_interruptor_decide -- tests/test_compose_sh.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws compose.sh '    exit 2' '    exit 0' --objetivo test_un_interruptor_que_no -- tests/test_compose_sh.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws compose.sh '"${FICHEROS[@]}" "$@"' '"${FICHEROS[@]}" $@' --objetivo test_los_argumentos -- tests/test_compose_sh.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws compose.sh 'docker compose --env-file "$RAIZ/claves.env" ' 'docker compose ' --objetivo test_el_interruptor_decide -- tests/test_compose_sh.py -q
```

- [ ] **Step 6: Commit**

```bash
git add despliegue/aws/compose.sh despliegue/aws/tests/test_compose_sh.py
git commit -m "compose.sh: la única orden de compose de la instancia, que lee el interruptor de CloudWatch"
```

---

### Task 4: the boot script writes the switch, adds the region and calls `compose.sh`

**Files:**
- Modify: `despliegue/aws/arranque.sh.plantilla` (the `claves.env` block, lines 66–77; lines 79–124)
- Test: `despliegue/aws/tests/test_arranque.py`, `despliegue/aws/tests/test_arranque_en_ubuntu.py`

**Interfaces:**
- Consumes: `compose.sh` (Task 3) at `$REPO/despliegue/aws/compose.sh`; `BOE_DEMO_REGION` (Task 2).
- Produces: on a new instance, `/opt/boe-demo/cloudwatch` holds `si\n` (or keeps what it held); `claves.env` holds `BOE_DEMO_REGION=<region>`. Task 6's switch writes the same file.

- [ ] **Step 1: Write the failing static tests**

Add at the end of `despliegue/aws/tests/test_arranque.py`:

```python
def test_toda_orden_de_compose_pasa_por_compose_sh():
    # Un `up` con otros ficheros recrearía la web con otro registro (diseño
    # 2026-10-29-registro-cloudwatch §5). Sólo queda la comprobación de la instalación.
    script = infra.renderizar_arranque(**VALORES)
    assert [linea.strip() for linea in script.splitlines() if "docker compose" in linea] == [
        "if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1 \\"]
    assert 'C="$REPO/despliegue/aws/compose.sh"' in script.splitlines()


def test_el_interruptor_se_escribe_antes_de_la_primera_orden_de_compose():
    script = infra.renderizar_arranque(**VALORES)
    assert script.index('if [ ! -f "$RAIZ/cloudwatch" ]; then') < script.index('"$C" build web')
```

- [ ] **Step 2: Write the failing harness tests**

In `despliegue/aws/tests/test_arranque_en_ubuntu.py`:

Replace the `"git"` entry of `STUBS` with (the fake clone now carries the real wrapper; the fake `docker` reads no compose file, so the YAML files are not needed there):

```python
    # El clone deja el repositorio con el compose.sh de verdad: el arranque lo llama.
    "git": REGISTRO + 'case " $* " in *" clone "*)\n'
           '  mkdir -p "${@: -1}/.git" "${@: -1}/despliegue/aws"\n'
           '  cp /e/extra/compose.sh "${@: -1}/despliegue/aws/compose.sh"\n'
           '  chmod 755 "${@: -1}/despliegue/aws/compose.sh" ;;\nesac\n',
```

In `CORRER`, after the `horneado` line, add:

```bash
if [ "$ESCENARIO" = interruptor_no ]; then mkdir -p /opt/boe-demo && echo no >/opt/boe-demo/cloudwatch; fi
```

and after `cp /var/log/boe-demo.log /e/salida/registro` add:

```bash
cp /opt/boe-demo/cloudwatch /e/salida/cloudwatch
cp /opt/boe-demo/claves.env /e/salida/claves
```

In `arrancar`, after writing `extra/aws`, add `shutil.copy(infra.PLANTILLA.with_name("compose.sh"), tmp_path / "extra" / "compose.sh")`, and add to the returned dict:

```python
        "cloudwatch": (salida / "cloudwatch").read_text(),
        "claves": (salida / "claves").read_text(),
```

The module docstring's list of fake commands needs no change: none is added. Add after `con`:

```python
#: Lo que `compose.sh` pasa a docker, sin y con el fichero de CloudWatch.
COMPOSE_DE_LA_DEMO = ("docker compose --env-file /opt/boe-demo/claves.env"
                      " -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml")
CLOUDWATCH = " -f despliegue/compose.cloudwatch.yml"


def de_compose(llamadas: list[str]) -> list[str]:
    """Las llamadas a `docker compose` del arranque, sin la comprobación de la instalación."""
    return [linea for linea in llamadas
            if linea.startswith("docker compose ") and linea != "docker compose version"]


def test_un_arranque_nuevo_enciende_el_interruptor_y_compose_lo_lee(tmp_path):
    r = arrancar(tmp_path, "normal")
    assert r["rc"] == [0]
    assert r["cloudwatch"] == "si\n"
    llamadas = de_compose(r["llamadas"][0])
    assert llamadas and all(linea.startswith(COMPOSE_DE_LA_DEMO + CLOUDWATCH + " ")
                            for linea in llamadas)
    assert "BOE_DEMO_REGION=eu-west-1" in r["claves"].splitlines()


def test_un_interruptor_apagado_se_respeta_y_compose_no_anade_cloudwatch(tmp_path):
    r = arrancar(tmp_path, "interruptor_no")
    assert r["rc"] == [0]
    assert r["listo"]
    assert r["cloudwatch"] == "no\n"
    llamadas = de_compose(r["llamadas"][0])
    assert llamadas and all(linea.startswith(COMPOSE_DE_LA_DEMO + " ")
                            and CLOUDWATCH not in linea for linea in llamadas)
```

- [ ] **Step 3: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_arranque.py despliegue/aws/tests/test_arranque_en_ubuntu.py -q`
Expected: the two static tests FAIL (the `C=(docker compose …)` array is still there). Every harness test, old and new, FAILS with `FileNotFoundError` on `salida/cloudwatch`: `arrancar` now reads it, and today's script never writes the switch.

- [ ] **Step 4: Implement in `arranque.sh.plantilla`**

In the `claves.env` block, after `echo "BOE_DEMO_MODELO=$MODELO"`, add:

```bash
      # Para compose.cloudwatch.yml: con la región escrita, Docker no la pregunta.
      echo "BOE_DEMO_REGION=$REGION"
```

Replace lines 79–81 (`cd "$REPO"` and the two-line `C=(…)` array) with:

```bash
# El interruptor del registro en CloudWatch (diseño 2026-10-29-registro-cloudwatch §5): una
# instancia nueva nace enviando. Si el fichero ya está, se respeta, también un `no` del dueño.
if [ ! -f "$RAIZ/cloudwatch" ]; then
  echo si >"$RAIZ/cloudwatch"
fi
# Toda orden de compose pasa por compose.sh, que lee el interruptor: un `up` con otros
# ficheros recrearía la web con otro registro.
C="$REPO/despliegue/aws/compose.sh"
```

Then replace every `"${C[@]}"` in the file with `"$C"` (nine places: `build web`, `up -d --wait`, `ollama pull`, `ollama list` inside `horneado`, `run --rm`, `cp`, `ollama create`, `up -d web`, `logs web`). The last line's hint becomes:

```bash
echo "web no dijo 'listo' en 15 min: $C logs web"
```

Check nothing is left: `grep -n 'C\[@\]\|docker compose' despliegue/aws/arranque.sh.plantilla` prints only line 38's `docker compose version`.

- [ ] **Step 5: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_arranque.py despliegue/aws/tests/test_arranque_en_ubuntu.py -q`
Expected: PASS, including every old harness scenario (the fake `docker`'s patterns, such as `*" build web"`, still match through the wrapper).

- [ ] **Step 6: Mutation checks**

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws arranque.sh.plantilla 'echo si >"$RAIZ/cloudwatch"' 'echo no >"$RAIZ/cloudwatch"' --objetivo test_un_arranque_nuevo -- tests/test_arranque_en_ubuntu.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws arranque.sh.plantilla 'if [ ! -f "$RAIZ/cloudwatch" ]; then' 'if true; then' --objetivo test_un_interruptor_apagado -- tests/test_arranque_en_ubuntu.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws arranque.sh.plantilla 'echo "BOE_DEMO_REGION=$REGION"' 'echo "BOE_DEMO_REGIONES=$REGION"' --objetivo test_un_arranque_nuevo -- tests/test_arranque_en_ubuntu.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws arranque.sh.plantilla '"$C" up -d web' 'docker compose up -d web' --objetivo test_toda_orden_de_compose -- tests/test_arranque.py -q
```

- [ ] **Step 7: Commit**

```bash
git add despliegue/aws/arranque.sh.plantilla despliegue/aws/tests/test_arranque.py despliegue/aws/tests/test_arranque_en_ubuntu.py
git commit -m "arranque: escribe el interruptor, pone la región en claves.env y llama a compose.sh"
```

---

### Task 5: `demo.sh` reads the web through `compose.sh` and gains `eventos`

**Files:**
- Modify: `despliegue/aws/demo.sh` (header comment, lines 1–8; `USO` and the first `case`, lines 12–17; `COMPOSE`, lines 37–38; `registro`, lines 121–127; a new `eventos` branch)
- Test: `despliegue/aws/tests/test_scripts.py` (the `nube` fixture, lines 42–90; new tests)

**Interfaces:**
- Consumes: the stack output `grupoRegistro` (Task 1); `compose.sh` (Task 3).
- Produces: `COMPOSE=/opt/boe-demo/repo/despliegue/aws/compose.sh` in `demo.sh`, which Task 6 uses; the reworked `nube` fixture, which Task 6 extends: `ssm="ejecutar"` rewrites every `/var/log` and `/opt/boe-demo` to the temporary instance folder and reports `Failed` when the command exits non-zero; the instance folder holds the real `compose.sh` at `repo/despliegue/aws/compose.sh`; `BOE_DEMO_RAIZ` points the wrapper at the folder; the fake `docker` prints a container id for `ps -a -q web` only when `web-creada` exists and prints the file `driver` for `inspect`.

- [ ] **Step 1: Rework the `nube` fixture**

In `despliegue/aws/tests/test_scripts.py`, replace the fixture's docstring with:

```python
    """Un `pulumi` y un `aws` de mentira delante en el PATH; `$SSM` dice qué contesta
    send-command (`bien`, `sin_registrar`, `denegado`, `lento`: sin registrar las dos
    primeras veces y después la instancia contesta `Failed`, o `ejecutar`: corre la orden
    con `sh`, con `demo.instancia` en lugar de `/var/log` y de `/opt/boe-demo`, y contesta
    `Failed` si la orden sale con otro código que 0). En `demo.instancia` está el
    `compose.sh` de verdad, y `BOE_DEMO_RAIZ` lo apunta ahí. El `docker` de mentira da un
    contenedor para `ps -a -q web` si existe `web-creada`, y para `inspect` el contenido de
    `driver`. `sleep` no espera. Cada `aws` apunta en `$LLAMADAS.paginador` el `AWS_PAGER`
    que ve."""
```

Change the `pulumi` stub to:

```python
    orden(stubs, "pulumi", 'case "${@: -1}" in idInstancia) echo i-0prueba ;;'
                           ' region) echo eu-west-1 ;;'
                           ' grupoRegistro) echo /prueba/grupo-del-stack ;; esac\n')
```

In the `aws` stub (an f-string: literal braces are doubled), change the `describe-instances` line and the `ejecutar` branches:

```
  *describe-instances*) echo "${{ESTADO_EC2:-running}}" ;;
```
```
      ejecutar)
        while [ "$1" != --parameters ]; do shift; done
        a=$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["commands"][0])' "$2")
        a=$(printf '%s' "$a" | sed "s|/var/log|$INSTANCIA|g; s|/opt/boe-demo|$INSTANCIA|g")
        rc=0; sh -c "$a" >"$LLAMADAS.salida" 2>&1 || rc=$?
        echo "$rc" >"$LLAMADAS.rc" ;;
```
```
    if [ "$SSM" = ejecutar ]; then
      if [ "$(cat "$LLAMADAS.rc")" = 0 ]; then printf 'Success\\t'; else printf 'Failed\\t'; fi
      cat "$LLAMADAS.salida"; exit 0
    fi
```

Replace the `docker` stub with:

```python
    orden(stubs, "docker", '''case "$*" in
  *" ps -a -q web") if [ -f "$INSTANCIA/web-creada" ]; then echo c0ffee; fi ;;
  "inspect "*) cat "$INSTANCIA/driver" ;;
  *" up -d web") ;;
  *) echo "web  | modelo listo" ;;
esac
''')
```

After `instancia.mkdir()`, add:

```python
    (instancia / "repo" / "despliegue" / "aws").mkdir(parents=True)
    shutil.copy(AQUI / "compose.sh", instancia / "repo" / "despliegue" / "aws" / "compose.sh")
```

Change `demo` to take the instance state and pass the wrapper's root:

```python
    def demo(*argumentos, ssm="bien", ec2="running"):
        entorno = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}",
                   "LLAMADAS": str(llamadas), "SSM": ssm, "INSTANCIA": str(instancia),
                   "BOE_DEMO_RAIZ": str(instancia), "ESTADO_EC2": ec2}
        return subprocess.run([str(AQUI / "demo.sh"), *argumentos], capture_output=True,
                              text=True, env=entorno, timeout=60)
```

Add after `PROGRESO` a helper used here and in Task 6:

```python
def compose_en(instancia: Path, *, cloudwatch: bool) -> str:
    """La llamada a docker que hace `compose.sh` en la instancia de mentira, sin la orden."""
    base = (f"docker compose --env-file {instancia}/claves.env"
            " -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml")
    return base + (" -f despliegue/compose.cloudwatch.yml" if cloudwatch else "")
```

- [ ] **Step 2: Run the existing tests against the rework**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_scripts.py -q`
Expected: PASS. `registro` still runs `cd /opt/boe-demo/repo && docker compose …`, which the new rewrite turns into `cd <instancia>/repo && docker compose …`, and the fake `docker` still prints `web  | modelo listo`.

- [ ] **Step 3: Write the failing tests**

Add after `test_registro_con_solo_progreso_no_falla_y_sigue_con_la_web`:

```python
def test_registro_pide_la_web_a_compose_sh(nube):
    # Por la orden de la instancia, que lee el interruptor (sin fichero: si).
    (nube.instancia / "boe-demo.log").write_text("paso 1\n")
    r = nube("registro", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert (compose_en(nube.instancia, cloudwatch=True) + " logs --tail 50 web"
            in nube.llamadas.read_text().splitlines())


def test_eventos_sigue_el_grupo_del_stack_desde_hace_una_hora(nube):
    r = nube("eventos")
    assert r.returncode == 0, r.stderr
    llamadas = nube.llamadas.read_text().splitlines()
    assert ("aws --region eu-west-1 logs tail /prueba/grupo-del-stack --follow --since 1h"
            " --format short") in llamadas
    # Lee CloudWatch: no pregunta por la instancia, así que vale con ella parada.
    assert not [linea for linea in llamadas if "ec2 " in linea or "ssm " in linea]


def test_eventos_acepta_otro_desde(nube):
    r = nube("eventos", "2d")
    assert r.returncode == 0, r.stderr
    assert [linea for linea in nube.llamadas.read_text().splitlines() if "logs tail" in linea] == [
        "aws --region eu-west-1 logs tail /prueba/grupo-del-stack --follow --since 2d"
        " --format short"]
```

The existing `test_demo_lee_las_salidas_del_stack_demo_y_no_del_seleccionado` already pins that `estado` reads only `idInstancia` and `region`: `grupoRegistro` must be read inside `eventos` only, because a stack deployed before this unit has no such output.

- [ ] **Step 4: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_scripts.py -q`
Expected: FAIL. `registro` calls docker without the CloudWatch file, and `eventos` exits 2 with the usage.

- [ ] **Step 5: Implement in `demo.sh`**

Header comment: after the `registro` line add:

```bash
#   eventos [desde]   el registro de la web en CloudWatch, en vivo (desde 1h por defecto)
```

Replace `USO=…` and the first `case`:

```bash
USO="uso: demo.sh encender | apagar | estado | tunel [puerto-local] | registro"
USO+=" | eventos [desde]"
if [ $# -lt 1 ]; then echo "$USO" >&2; exit 2; fi
case "$1" in
  encender | apagar | estado | tunel | registro | eventos) ;;
  *) echo "$USO" >&2; exit 2 ;;
esac
```

Replace the two `COMPOSE` lines with:

```bash
# La orden de compose de la instancia, la única (diseño 2026-10-29-registro-cloudwatch §5):
# lee el interruptor de CloudWatch, y un `up` con otros ficheros recrearía la web con otro
# registro.
COMPOSE=/opt/boe-demo/repo/despliegue/aws/compose.sh
```

In `registro`, change the `remoto` line to:

```bash
    remoto "$SIN_PROGRESO | tail -n 50; $COMPOSE logs --tail 50 web"
```

Add a branch before the closing `esac`:

```bash
  eventos)
    # Por qué aquí y no arriba con la instancia: un stack anterior al registro en CloudWatch
    # no tiene esa salida, y leerla arriba rompería todas las órdenes hasta el `pulumi up`.
    GRUPO=$(pulumi stack output --stack demo grupoRegistro)
    aws_ logs tail "$GRUPO" --follow --since "${2:-1h}" --format short
    ;;
```

- [ ] **Step 6: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_scripts.py -q`
Expected: PASS.

- [ ] **Step 7: Mutation checks**

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '$COMPOSE logs --tail 50 web' 'cd /opt/boe-demo/repo && docker compose --env-file /opt/boe-demo/claves.env -f despliegue/docker-compose.demo.yml -f despliegue/compose.aws.yml logs --tail 50 web' --objetivo test_registro_pide_la_web -- tests/test_scripts.py -q
```

(That one puts back today's command, which calls docker without the CloudWatch file. The single quotes keep `&&` away from zsh.)

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '--since "${2:-1h}"' '--since "${2:-2h}"' --objetivo test_eventos_sigue -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh 'aws_ logs tail "$GRUPO"' 'aws_ logs tail /boe-demo/web' --objetivo test_eventos_sigue -- tests/test_scripts.py -q
```

- [ ] **Step 8: Commit**

```bash
git add despliegue/aws/demo.sh despliegue/aws/tests/test_scripts.py
git commit -m "demo.sh: registro por compose.sh y la orden eventos, que sigue el grupo del stack"
```

---

### Task 6: `demo.sh cloudwatch si|no` and an `estado` that shows the switch and the driver

**Files:**
- Modify: `despliegue/aws/demo.sh` (header, `USO`, the first `case`, a new validation block after the `tunel` one, `LISTO` moved to the top, two new functions, `encender`, `estado`, a new `cloudwatch` branch)
- Test: `despliegue/aws/tests/test_scripts.py`

**Interfaces:**
- Consumes: `COMPOSE` and the reworked `nube` fixture with `compose_en` (Task 5); the switch file contract (Task 3).
- Produces: `esperar_web` (shared by `encender` and `cloudwatch`, ends the script with 0 or 1), `orden_interruptor <si|no>` and `pregunta_estado`, both printing a POSIX `sh` script for SSM.

- [ ] **Step 1: Write the failing tests**

In the `nube` fixture, add a fake `curl` next to the fake `sleep` (the wait loop runs `curl` on the instance, and `ejecutar` mode runs it here):

```python
    orden(stubs, "curl", "")
```

Add these tests after the `eventos` ones:

```python
def envios(nube) -> list[str]:
    return [linea for linea in nube.llamadas.read_text().splitlines() if "send-command" in linea]


def ups(nube) -> list[str]:
    return [linea for linea in nube.llamadas.read_text().splitlines()
            if linea.startswith("docker compose ") and linea.endswith(" up -d web")]


@pytest.mark.parametrize("argumentos", [(), ("sí",), ("off",), ("",)])
def test_cloudwatch_sin_si_ni_no_dice_el_uso_y_no_llama_a_nadie(nube, argumentos):
    r = nube("cloudwatch", *argumentos)
    assert r.returncode == 2
    assert "demo.sh cloudwatch: si o no" in r.stderr
    assert "uso: demo.sh encender" in r.stderr
    assert not nube.llamadas.exists()


def test_cloudwatch_con_la_instancia_parada_pide_encender_y_no_manda_nada(nube):
    r = nube("cloudwatch", "no", ec2="stopped")
    assert r.returncode == 1
    assert "demo.sh encender" in r.stderr
    assert not envios(nube)


def test_cloudwatch_antes_de_crear_la_web_escribe_el_interruptor_y_no_toca_contenedores(nube):
    r = nube("cloudwatch", "no", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert (nube.instancia / "cloudwatch").read_text() == "no\n"
    assert not ups(nube)
    assert "el primer arranque no ha terminado" in r.stdout
    assert len(envios(nube)) == 1


def test_cloudwatch_con_la_web_creada_y_el_arranque_a_medias_la_recrea_sin_esperar(nube):
    (nube.instancia / "web-creada").touch()
    r = nube("cloudwatch", "no", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert ups(nube) == [compose_en(nube.instancia, cloudwatch=False) + " up -d web"]
    assert "el primer arranque no ha terminado" in r.stdout
    assert len(envios(nube)) == 1


@pytest.mark.parametrize(("valor", "antes", "con_cloudwatch"), [
    ("si", "no\n", True), ("no", "si\n", False)])
def test_cloudwatch_con_la_demo_lista_recrea_la_web_y_espera_a_que_conteste(
        nube, valor, antes, con_cloudwatch):
    (nube.instancia / "web-creada").touch()
    (nube.instancia / "LISTO").touch()
    (nube.instancia / "cloudwatch").write_text(antes)
    r = nube("cloudwatch", valor, ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert (nube.instancia / "cloudwatch").read_text() == f"{valor}\n"
    assert ups(nube) == [compose_en(nube.instancia, cloudwatch=con_cloudwatch) + " up -d web"]
    # La segunda orden es la espera de `encender`, y la web contesta.
    assert len(envios(nube)) == 2
    assert r.stdout.splitlines()[-1] == "lista: demo.sh tunel"


def test_cloudwatch_en_una_instancia_sin_compose_sh_no_escribe_nada_y_lo_dice(nube):
    # Una instancia arrancada con un código anterior: el `pulumi up` va primero.
    (nube.instancia / "repo" / "despliegue" / "aws" / "compose.sh").unlink()
    r = nube("cloudwatch", "no", ssm="ejecutar")
    assert r.returncode == 1
    assert "pulumi up la reemplaza" in r.stderr
    assert not (nube.instancia / "cloudwatch").exists()


@pytest.mark.parametrize(("interruptor", "web", "lineas"), [
    ("no\n", "json-file", ["cloudwatch: interruptor no; registro de la web: json-file"]),
    (None, "awslogs", ["cloudwatch: interruptor si; registro de la web: awslogs"]),
    (None, None, ["cloudwatch: interruptor si; registro de la web: sin crear"]),
    ("no\n", "awslogs", ["cloudwatch: interruptor no; registro de la web: awslogs",
                         "cloudwatch: no coinciden; demo.sh cloudwatch no los iguala"
                         " (reinicia la web)"]),
])
def test_estado_dice_el_interruptor_y_con_que_registra_la_web(nube, interruptor, web, lineas):
    (nube.instancia / "LISTO").touch()
    if interruptor is not None:
        (nube.instancia / "cloudwatch").write_text(interruptor)
    if web is not None:
        (nube.instancia / "web-creada").touch()
        (nube.instancia / "driver").write_text(web + "\n")
    r = nube("estado", ssm="ejecutar")
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "instancia i-0prueba: running", "Success\tprimer arranque: terminado", *lineas]
    # En la misma orden de SSM que antes: describe-instances, send-command, wait, invocation.
    assert len([linea for linea in nube.llamadas.read_text().splitlines()
                if linea.startswith("aws ")]) == 4
```

- [ ] **Step 2: Run them to check they fail**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_scripts.py -q`
Expected: FAIL. `cloudwatch` exits 2 with the bare usage (no "si o no" line), and `estado` prints no `cloudwatch:` line.

- [ ] **Step 3: Implement in `demo.sh`**

Header comment: change the `estado` line and add the `cloudwatch` lines, so the block reads:

```bash
#   encender          arranca la instancia y espera a que la web conteste (20 min)
#   apagar            la para: sólo se paga el disco
#   estado            si está en marcha, si su primer arranque terminó y el interruptor
#   tunel [puerto]    http://localhost:<puerto> (8080 por defecto) -> su 127.0.0.1:8000
#   registro          las últimas líneas del arranque y de la web
#   cloudwatch si|no  envía o deja de enviar el registro de la web a CloudWatch; recrea
#                     la web (diseño 2026-10-29-registro-cloudwatch §5)
#   eventos [desde]   el registro de la web en CloudWatch, en vivo (desde 1h por defecto)
```

`USO` and the first `case`:

```bash
USO="uso: demo.sh encender | apagar | estado | tunel [puerto-local] | registro"
USO+=" | cloudwatch si|no | eventos [desde]"
if [ $# -lt 1 ]; then echo "$USO" >&2; exit 2; fi
case "$1" in
  encender | apagar | estado | tunel | registro | cloudwatch | eventos) ;;
  *) echo "$USO" >&2; exit 2 ;;
esac
```

After the `tunel` validation block (`fi` at line 31), add:

```bash
# Como el puerto, un valor del interruptor mal escrito se dice antes de preguntar nada.
if [ "$1" = cloudwatch ]; then
  case "${2:-}" in
    si | no) ;;
    *)
      echo "demo.sh cloudwatch: si o no, no '${2:-}'" >&2
      echo "$USO" >&2
      exit 2
      ;;
  esac
fi
```

After `COMPOSE=…`, add the check `estado` used to define inline (and delete its two lines inside `estado`):

```bash
LISTO='test -f /opt/boe-demo/LISTO && echo "primer arranque: terminado"'
LISTO+=' || echo "primer arranque: en curso"'
```

After `remoto() { … }`, add three functions:

```bash
# Espera a que la web conteste, hasta 40 intentos de 30 s (20 min), y termina el script:
# «lista» y 0, o el último error de AWS y 1. La usan `encender` y `cloudwatch`.
esperar_web() {
  # Por qué capturar la salida y no `remoto … | grep -q`: grep sale al primer acierto y,
  # con pipefail, el SIGPIPE de quien escribe vuelve falso el `if`. Los errores de AWS
  # van a un fichero para decir el último si se rinde.
  ERRORES=$(mktemp "${TMPDIR:-/tmp}/demo-esperar.XXXXXX")
  trap 'rm -f "$ERRORES"' EXIT
  ULTIMO_ERROR=""
  CONTESTA='test -f /opt/boe-demo/LISTO && curl -fsS -o /dev/null http://127.0.0.1:8000/'
  for _ in $(seq 1 40); do
    SALIDA=$(remoto "$CONTESTA" 2>"$ERRORES") || SALIDA=""
    # Por qué siempre: un intento sin error lo borra, y al rendirse sólo sale el del último.
    ULTIMO_ERROR=$(cat "$ERRORES")
    case "$SALIDA" in
      Success*)
        echo "lista: demo.sh tunel"
        exit 0
        ;;
    esac
    sleep 30
  done
  echo "no contestó en 20 min: demo.sh registro" >&2
  if [ -n "$ULTIMO_ERROR" ]; then
    echo "el último error de AWS:" >&2
    echo "$ULTIMO_ERROR" >&2
  fi
  exit 1
}

# La orden del interruptor en la instancia ($1: si o no). Sin compose.sh, la instancia es
# anterior a este código y no escribe nada. Si el arranque ya creó la web, la recrea con el
# interruptor nuevo (`up -d web` sólo la recrea si su registro cambia). Si no, no toca
# ningún contenedor: el arranque lee el interruptor al crearla. Acaba diciendo si el
# arranque terminó.
orden_interruptor() {
  cat <<EOF
[ -x $COMPOSE ] || { echo "la instancia no tiene $COMPOSE: pulumi up la reemplaza"; exit 1; }
printf '%s\n' $1 >/opt/boe-demo/cloudwatch || exit 1
if [ -n "\$($COMPOSE ps -a -q web)" ]; then $COMPOSE up -d web 2>&1 || exit 1; fi
$LISTO
EOF
}

# Lo que `estado` pregunta a la instancia, en una sola orden de SSM: si el arranque terminó,
# el interruptor como lo lee compose.sh (sin fichero, si) y el driver con que se creó la web.
# El driver es lo que de verdad envía; el interruptor sólo dice qué usará el próximo `up`.
pregunta_estado() {
  cat <<EOF
$LISTO
I=\$(cat /opt/boe-demo/cloudwatch 2>/dev/null || echo si)
W=\$($COMPOSE ps -a -q web 2>/dev/null)
D="sin crear"
if [ -n "\$W" ]; then D=\$(docker inspect -f '{{.HostConfig.LogConfig.Type}}' "\$W"); fi
echo "cloudwatch: interruptor \$I; registro de la web: \$D"
case "\$I \$D" in
  "si awslogs" | "no json-file" | *" sin crear") ;;
  *) echo "cloudwatch: no coinciden; demo.sh cloudwatch \$I los iguala (reinicia la web)" ;;
esac
EOF
}
```

(The heredocs are unquoted on purpose: `$COMPOSE`, `$LISTO` and `$1` expand on the Mac, and the escaped `\$` reach the instance's shell. Their bodies sit at column 0; the closing `EOF` must too.)

Replace the body of `encender` after `aws_ ec2 wait instance-running …` with:

```bash
    echo "en marcha; esperando a la web (hasta 20 min; la primera vez, más: descarga y hornea)"
    esperar_web
    ;;
```

In `estado`, delete the two `LISTO=` lines and change `if ! remoto "$LISTO" 2>"$ERRORES"; then` to:

```bash
      if ! remoto "$(pregunta_estado)" 2>"$ERRORES"; then
```

Add a branch before `eventos)`:

```bash
  cloudwatch)
    ESTADO=$(aws_ ec2 describe-instances --instance-ids "$ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text)
    if [ "$ESTADO" != running ]; then
      echo "instancia $ID: $ESTADO; el interruptor vive en ella: demo.sh encender primero" >&2
      exit 1
    fi
    SALIDA=$(remoto "$(orden_interruptor "$2")") || exit 1
    case "$SALIDA" in
      Success*) ;;
      *)
        echo "la instancia no cambió el interruptor:" >&2
        echo "$SALIDA" >&2
        exit 1
        ;;
    esac
    echo "interruptor de CloudWatch: $2"
    case "$SALIDA" in
      *"primer arranque: terminado"*)
        # Un minuto, o unos 4 si Ollama sacó el modelo de memoria (224,9 s en frío,
        # hechos-medidos.md, 2026-10-25).
        echo "esperando a que la web conteste"
        esperar_web
        ;;
      *) echo "el primer arranque no ha terminado: creará la web con este interruptor" ;;
    esac
    ;;
```

- [ ] **Step 4: Run the tests to check they pass**

Run: `uv run --project despliegue/aws pytest despliegue/aws/tests/test_scripts.py -q`
Expected: PASS, the old `encender` and `estado` tests included (`bien` mode still answers `Success\tprimer arranque: terminado`, so `estado`'s last line and its four `aws` calls are unchanged).

- [ ] **Step 5: Mutation checks**

```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh "printf '%s\n' \$1 >/opt/boe-demo/cloudwatch" "printf '%s\n' si >/opt/boe-demo/cloudwatch" --objetivo test_cloudwatch_antes_de_crear -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh 'if [ -n "\$($COMPOSE ps -a -q web)" ]; then' 'if true; then' --objetivo test_cloudwatch_antes_de_crear -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '*"primer arranque: terminado"*)' '*"nunca"*)' --objetivo test_cloudwatch_con_la_demo_lista -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '"si awslogs" | "no json-file"' '"si awslogs" | "no awslogs"' --objetivo test_estado_dice -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '[ -x $COMPOSE ] ||' 'true ||' --objetivo test_cloudwatch_en_una_instancia_sin -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh '    si | no) ;;' '    si | no | sí) ;;' --objetivo test_cloudwatch_sin_si_ni_no -- tests/test_scripts.py -q
```
```bash
uv run --project despliegue/aws python tests/apoyo/mutar.py --raiz despliegue/aws demo.sh 'if [ "$ESTADO" != running ]; then' 'if false; then' --objetivo test_cloudwatch_con_la_instancia_parada -- tests/test_scripts.py -q
```

In the first one, check with `grep -n "printf '%s" despliegue/aws/demo.sh` that `VIEJO` matches the file's text (the `\n` is two characters there, and zsh's double quotes keep `\n` as is). If the helper reports 0 occurrences, fix the quoting, not the code.

- [ ] **Step 6: Commit**

```bash
git add despliegue/aws/demo.sh despliegue/aws/tests/test_scripts.py
git commit -m "demo.sh: el interruptor de CloudWatch, y estado dice el interruptor y el driver de la web"
```

---

### Task 7: the runbook

**Files:**
- Modify: `despliegue/aws/LEEME.md` (step 3's `pulumi preview` comment, lines 139–142; *Medir*'s `C=` lines 172–173; a new section after *El día de la demo*; *Quitarlo todo*'s check, after line 330)
- Modify: `despliegue/LEEME.md` (*En AWS*, line 133)
- Test: the doc guards, `uv run pytest tests/guardas tests/apoyo/test_puntos_de_entrada.py`

**Interfaces:**
- Consumes: every name above: `demo.sh cloudwatch si|no`, `demo.sh eventos [desde]`, `compose.sh`, `/boe-demo/web`, the five query names.

- [ ] **Step 1: Step 3's preview comment**

Replace the comment after `pulumi preview` with:

```
   pulumi preview   # por crear: los dieciocho recursos (bucket, su bloqueo, dos objetos,
                    # rol, anexo, dos políticas, perfil, grupo sin entrada, instancia,
                    # presupuesto, el grupo del registro y sus cinco consultas guardadas)
                    # más la fila del propio stack de Pulumi y, según la versión, la del
                    # proveedor de aws
```

- [ ] **Step 2: *Medir*'s `C`**

Replace the two `C=` lines with:

```bash
# La orden de compose de la demo, la única: lee el interruptor de CloudWatch.
C=/opt/boe-demo/repo/despliegue/aws/compose.sh
```

Every later `$C` in the runbook keeps working, `systemd-run … "$C exec …"` included.

- [ ] **Step 3: The new section, after *El día de la demo***

````markdown
## El registro de la web en CloudWatch

La salida de la web va también al grupo `/boe-demo/web` de CloudWatch Logs, que la guarda 90
días (diseño `docs/superpowers/specs/2026-10-29-registro-cloudwatch-design.md`). Es lo mismo
que enseña `registro`: una línea JSON por evento, con la pregunta y el SQL tapados. La base,
Ollama y el primer arranque se quedan en la instancia. Cabe en el cupo gratuito: al tope
diario del chat la web escribe 16,2 MB al mes, y el cupo es de 5 GB (diseño §1.5).

Para leerlo desde el Mac, también con la instancia parada:

```bash
despliegue/aws/demo.sh eventos        # la última hora y lo que vaya llegando; Ctrl-C deja de mirar
despliegue/aws/demo.sh eventos 2d     # desde hace dos días
```

En la consola, *CloudWatch → Logs Insights → Consultas guardadas*, la carpeta `boe-demo` tiene
cinco: `preguntas` (cuántas por resultado y día, con la mediana y el p95 de los segundos),
`peticiones`, `errores`, `rechazos` y `arranques` (qué modelo y qué huella sirvieron desde
cada arranque).

**El interruptor.** Una instancia nueva nace enviando. Para dejar de enviar, y para volver:

```bash
despliegue/aws/demo.sh cloudwatch no
despliegue/aws/demo.sh cloudwatch si
despliegue/aws/demo.sh estado         # el interruptor y con qué registra la web ahora
```

Cambiarlo recrea la web: un minuto sin contestar, o unos 4 si Ollama había sacado el modelo de
memoria. No lo cambies en mitad de una demo. Aguanta `apagar` y `encender`. Con el interruptor
en `no`, el registro se queda en la instancia (5 ficheros de 10 MB) y `registro` lo enseña
igual. La primera vez, `pulumi up` antes que nada: una instancia arrancada con un código
anterior no tiene `compose.sh`, y `cloudwatch` se niega diciéndolo.

Si `eventos` no enseña nada nuevo con el interruptor en `si`, Docker no puede escribir en el
grupo: la web sigue contestando y esas líneas se pierden. En una sesión en la instancia (como
en *Medir*), `journalctl -u docker | grep awslogs` dice por qué, y `demo.sh cloudwatch no`
corta los reintentos.
````

- [ ] **Step 4: *Quitarlo todo***

After the `aws budgets describe-budgets …` command, inside the same fenced block, add:

```bash
aws logs describe-log-groups --log-group-name-prefix /boe-demo \
  --query 'logGroups[].logGroupName'
aws logs describe-query-definitions --query-definition-name-prefix boe-demo/ \
  --query 'queryDefinitions[].name'
```

- [ ] **Step 5: `despliegue/LEEME.md`**

In *En AWS*, replace "`compose.aws.yml` encima de este compose" with "`compose.aws.yml` encima de este compose (y, con el interruptor del registro, `compose.cloudwatch.yml`)".

- [ ] **Step 6: Run the doc guards**

Run: `uv run pytest tests/guardas tests/apoyo/test_puntos_de_entrada.py -q`
Expected: PASS (165 before this unit). `test_modelo_aws.py` reads both LEEMEs, `compose.sh` and the new YAML file: none names a model tag.

- [ ] **Step 7: Commit**

```bash
git add despliegue/aws/LEEME.md despliegue/LEEME.md
git commit -m "LEEME: el registro en CloudWatch, su interruptor, compose.sh como \$C y la comprobación al quitarlo todo"
```

---

### Task 8: the finish line

**Files:**
- Modify: `PROGRESS.md` (a new §86 above §85, line 2177)
- Modify: `docs/superpowers/specs/estado-actual.md` (*Now*, a bullet after the trazas-phoenix one; the heading's date)
- Modify: `docs/superpowers/specs/pendientes.md` (§5 *Next*, lines 142–145)
- Modify: `docs/superpowers/specs/2026-10-20-registro-design.md` (the pointer at line 163)

- [ ] **Step 1: The whole AWS suite, lint and types**

```bash
uv run --project despliegue/aws pytest despliegue/aws/tests -q
uv run ruff check
uv run mypy
```

Expected: all pass, no skips reported. Write down the AWS test count.

- [ ] **Step 2: The full root suite**

This unit touches `despliegue/`, which skips the ladder (`pruebas.md`). Run it in the foreground with a 600000 ms timeout:

```bash
uv run pytest -n auto
```

Expected: PASS. Write down the count and the time. If it fails, stop and report the output; do not write the PROGRESS section.

- [ ] **Step 3: The PROGRESS section**

Insert above the `## 85.` heading a section in the style of §85, in English, headed:

```markdown
## 86. Unit registro-cloudwatch: the AWS demo's web log in CloudWatch, behind a switch. Built 2026-10-30, branch `cloudwatch`
```

It says, in plain sentences:

- what was built (the eight files and what each does, in one paragraph), with the design and this plan linked;
- the owner's decisions DC-1 to DC-6, by number, in one line;
- the tests added per file and the two suite counts and times from Steps 1–2;
- a table of the mutation checks from Tasks 1–6: file, mutation, target test, verdict;
- what is not verified: nothing ran on AWS. `pulumi preview`, `pulumi up` and the live checks of the design's §10.2–10.6 are the owner's, in the order of §12, and whether Ubuntu's `docker.io` build carries the `awslogs` driver is unknown until §10.3;
- not merged, not pushed.

- [ ] **Step 4: The state documents**

`estado-actual.md`: change the heading to `## Now (2026-10-30)` and add after the trazas-phoenix bullet:

```markdown
- The AWS demo's web log in CloudWatch (unit registro-cloudwatch, §86), built on branch
  `cloudwatch`, not merged: Pulumi adds the group `/boe-demo/web` (90 days), a write policy and
  five saved queries; `despliegue/aws/compose.sh` is the instance's one compose command and reads
  the switch `demo.sh cloudwatch si|no`; `demo.sh eventos` follows the group. Nothing ran on AWS:
  the owner's `pulumi up` and the live checks of
  [the design's §10](2026-10-29-registro-cloudwatch-design.md) come next.
```

`pendientes.md` §5: replace the *Queued* paragraph with:

```markdown
Built, waiting for the owner: the web's log in CloudWatch, behind a switch
([design](2026-10-29-registro-cloudwatch-design.md), `PROGRESS.md` §86), on branch `cloudwatch`,
not merged. The owner merges it, then runs `preparar.sh`, `pulumi preview` and `pulumi up`, and
the live checks of the design's §10. After it, the next unit is whichever item above the owner
ranks first.
```

`2026-10-20-registro-design.md` line 163: change "Not built yet.)*" to "Built 2026-10-30 on branch `cloudwatch`, `PROGRESS.md` §86.)*".

- [ ] **Step 5: Doc guards and commit**

```bash
uv run pytest tests/guardas tests/apoyo/test_puntos_de_entrada.py -q
git add PROGRESS.md docs/superpowers/specs/estado-actual.md docs/superpowers/specs/pendientes.md docs/superpowers/specs/2026-10-20-registro-design.md
git commit -m "Docs de la unidad registro-cloudwatch: PROGRESS, estado-actual y pendientes"
```

- [ ] **Step 6: Critique**

Ask an independent reviewer (superpowers:requesting-code-review, Opus) for the branch's diff against `main`, given the design and this plan, not a summary of the work. Check each finding against the code or by running it before acting on it. Fix the ones that hold with a failing test first, rerun the AWS suite (and the full root suite if a fix touches anything outside `despliegue/aws/`), and note the findings and fixes in §86.

- [ ] **Step 7: Stop**

Merging into `main` and pushing are the owner's word. Report the branch, the commits and what is left for the owner.

---

## The owner's steps, after the merge

From the design's §12, in order: `despliegue/aws/preparar.sh`; `pulumi preview` from `despliegue/aws`, which should list seven resources to create (the log group, the write policy, five queries), the instance's replacement and the `codigo` object's update, and nothing else; `pulumi up`; then the checks of §10.3 to §10.6 (`docker info --format '{{.Plugins.Log}}'` lists `awslogs`, `eventos` shows `web.listo` and a question, the switch both ways survives `apagar` and `encender`, and `pulumi destroy` leaves no group and no query). `pulumi up` comes before using the new `demo.sh`: an instance booted from an older commit has no `compose.sh`.
