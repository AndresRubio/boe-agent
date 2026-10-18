"""Guarda de CI: ningún agregado del código, de las migraciones, de los CSV de
`datos/` ni del SQL de `despliegue/` suma, promedia o toma el máximo/mínimo de
`importe`; en los dos CSV con SQL del chat, tampoco de `importe_adjudicacion`.

Ver docs/superpowers/specs/storage/02-importes.md: BDNS publica dos columnas
de importe. `ayuda_equivalente` es la autoritativa; `importe` es el valor
facial, y solo coinciden en el 99,3% de los casos. Donde divergen son
garantías -- el Estado no ha entregado dinero, ha asumido un riesgo -- y en
el peor caso medido agregar `importe` sobreestima el dinero público 16,7
veces. La regla de este proyecto de nombrar los campos en español cuesta
aquí una propiedad de seguridad: `importe` se sienta al lado de
`ayuda_equivalente` pareciendo más autoritativo de lo que es. El spec pide
sustituir esa pérdida por una comprobación mecánica, por su nombre: "A CI
test asserts no aggregate query references `importe`".

El escáner vive aquí mismo, no en `src/`: esta tarea no toca producción, solo
añade la guarda.

También cubre la forma extraída de JSON: la tabla `cuarentena` de esta misma
unidad guarda en una columna `parcial jsonb` lo que sí se pudo normalizar de
un registro rechazado, `importe` incluido, así que
`sum((parcial->>'importe')::numeric)` es SQL real que alguien de este
proyecto puede escribir, no un caso de laboratorio.

Límites conocidos y deliberados: el escáner no resuelve alias de columna
definidos en un CTE (`WITH x AS (SELECT importe AS total_bruto ...) SELECT
sum(total_bruto) ...` se colaría) ni en una subconsulta del FROM (`SELECT
sum(t) FROM (SELECT importe AS t FROM concesion) s`, igual). Tampoco mira los
agregados que no están en `AGREGADOS` (`count`, que cuenta y no suma dinero,
`string_agg`, `bool_and`, `regr_*`, `corr`, `covar_*`…), un agregado definido
por alguien ni el SQL armado en una cadena (`format('sum(%I)', 'importe')`).
Cubrir eso exigiría analizar SQL de verdad, no buscar un patrón de texto, y
eso es una herramienta distinta.
"""

import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]

# Desde C2 (2026-10-17) el escáner mira el argumento entero de cada agregado.
# Antes buscaba `(sum|avg|min|max)(` seguido de `importe`, con como mucho un
# paréntesis de cast de por medio, y se le escapaban `sum(DISTINCT importe)`,
# `sum(coalesce(importe, 0))`, `avg(nullif(importe, 0))`, `sum(round(importe,
# 2))` y `sum(CASE WHEN x THEN importe END)` (medido: las cinco salían limpias).
#
# Ahora: cada `sum(`, `avg(`, `min(` o `max(` (palabra completa, con o sin
# espacio antes del paréntesis) abre un argumento que llega hasta su paréntesis
# de cierre, contando los que se abren y se cierran dentro. Lo que queda fuera
# del paréntesis no cuenta: `sum(x) FILTER (WHERE importe > 0)` agrega `x`. Dentro
# del argumento se busca `importe` suelto: ni precedido ni seguido de una letra,
# un dígito o `_`. Así `ayuda_supera_importe` (columna real de `concesion`) e
# `importe_total` no cuentan, y sí `c.importe`, `"importe"` y la forma extraída
# de JSON, `parcial->>'importe'`.
#
# Desde la revisión adversaria (2026-10-18) los agregados son los de
# `AGREGADOS`: también los de dispersión, los que juntan en un array o un JSON y
# los de conjunto ordenado, cuyo `importe` va en `WITHIN GROUP (ORDER BY ...)`,
# que se mira como un segundo argumento. El nombre puede ir entre comillas
# (`"sum"(importe)`), con su esquema (`pg_catalog.sum`) y con espacio o salto de
# línea antes del paréntesis.
#
# `total` no está en la alternancia: no es una función de agregado SQL, y
# una rama que nunca puede acertar en código real solo añade superficie
# para un falso positivo el día que alguien nombre una columna o variable
# `total(...)`.
AGREGADOS = ("sum", "avg", "min", "max", "stddev", "stddev_pop", "stddev_samp", "variance",
             "var_pop", "var_samp", "array_agg", "jsonb_agg", "json_agg", "percentile_cont",
             "percentile_disc", "mode")
INICIO_DE_AGREGADO = re.compile(
    rf'(?<![\w"])"?(?:{"|".join(AGREGADOS)})(?!\w)"?\s*\(', re.IGNORECASE)
DENTRO_DEL_GRUPO = re.compile(r"\s*WITHIN\s+GROUP\s*\(", re.IGNORECASE)
IMPORTE_SUELTO = re.compile(r"(?<!\w)importe(?!\w)", re.IGNORECASE)
#: Sólo en los CSV con SQL del chat: el dinero de un contrato se suma por lote
#: (`importe_lote` donde `representa_al_lote`) o por adjudicatario (`importe_propio`).
IMPORTE_ADJUDICACION_SUELTO = re.compile(r"(?<!\w)importe_adjudicacion(?!\w)", re.IGNORECASE)


def _argumento(texto: str, abre: int) -> tuple[str, int]:
    """Lo que hay entre el paréntesis de `texto[abre]` y el que lo cierra, sin
    ellos, y la posición tras el que cierra; hasta el final de `texto` si no se
    cierra."""
    profundidad = 0
    for i in range(abre, len(texto)):
        if texto[i] == "(":
            profundidad += 1
        elif texto[i] == ")":
            profundidad -= 1
            if profundidad == 0:
                return texto[abre + 1:i], i + 1
    return texto[abre + 1:], len(texto)


def _agregados_de_importe(texto: str, *, con_importe_adjudicacion: bool = False) -> list[str]:
    """Aplica el escáner a `texto` y devuelve cada agregado que lo infringe,
    como `nombre(argumento)`. Con `con_importe_adjudicacion`, también los que
    agregan `importe_adjudicacion` (para los CSV con SQL del chat).

    Es la única pieza de lógica que existe para esta guarda: si está rota, el
    repositorio se declara limpio para siempre y nadie se entera --
    exactamente el defecto que este proyecto lleva catorce instancias
    registradas persiguiendo. Por eso `TestElEscanerMismo` la ejercita a
    fondo, con positivos y negativos reales, antes de que
    `TestNingunAgregadoEnElRepositorio` la use contra el repositorio.
    """
    patrones = [IMPORTE_SUELTO]
    if con_importe_adjudicacion:
        patrones.append(IMPORTE_ADJUDICACION_SUELTO)
    hallados = []
    for inicio in INICIO_DE_AGREGADO.finditer(texto):
        argumento, fin = _argumento(texto, inicio.end() - 1)
        grupo = DENTRO_DEL_GRUPO.match(texto, fin)
        if grupo:
            orden, _ = _argumento(texto, grupo.end() - 1)
            argumento = f"{argumento}) WITHIN GROUP ({orden}"
        if any(p.search(argumento) for p in patrones):
            hallados.append(f"{inicio.group(0)}{argumento})")
    return hallados


class TestElEscanerMismo:
    """El canario. Sin él, un repositorio vacío de ocurrencias (como este,
    hoy: la tabla `concesion` todavía no existe en esta rama) hace pasar la
    guarda sin haber probado nada sobre el escáner mismo."""

    @pytest.mark.parametrize(
        "fragmento",
        [
            "SUM(importe)",
            "sum( importe )",
            "SUM(c.importe)",
            "AVG(concesion.importe)",
            "Sum(Importe)",
            "sum(IMPORTE)",
            "MIN(importe)",
            "MAX(importe)",
            "SUM(\n    importe\n)",
            "sum(\n  concesion.importe\n)",
            "SELECT SUM(importe) FROM concesion",
            "sum(parcial->>'importe')",
            "sum(parcial ->> 'importe')",
            "SUM((parcial->>'importe')::numeric)",
            "SUM((parcial ->> 'importe')::numeric)",
            "avg(parcial->'importe')",
            "avg(parcial -> 'importe')",
            "MAX((parcial->'importe')::numeric)",
            "MIN((parcial -> 'importe')::numeric)",
            # C2: envuelto dentro del argumento, que el patrón de antes no veía.
            "sum(DISTINCT importe)",
            "sum(coalesce(importe,0))",
            "sum(CASE WHEN x THEN importe END)",
            "avg(nullif(importe,0))",
            "sum(round(importe,2))",
            "SUM(c.ayuda_equivalente + coalesce(c.importe, 0))",
            "max(coalesce((parcial->>'importe')::numeric, 0))",
        ],
        ids=[
            "sum-mayusculas",
            "sum-con-espacios",
            "sum-calificado-corto",
            "avg-calificado-largo",
            "capitalizado",
            "minusculas-con-importe-mayusculas",
            "min",
            "max",
            "salto_de_linea_tras_parentesis",
            "salto_de_linea_con_calificador",
            "dentro_de_una_consulta_completa",
            "json_doble_flecha_sin_cast_sin_espacios",
            "json_doble_flecha_sin_cast_con_espacios",
            "json_doble_flecha_con_cast_sin_espacios",
            "json_doble_flecha_con_cast_con_espacios",
            "json_flecha_simple_sin_cast_sin_espacios",
            "json_flecha_simple_sin_cast_con_espacios",
            "json_flecha_simple_con_cast_sin_espacios",
            "json_flecha_simple_con_cast_con_espacios",
            "distinct",
            "coalesce",
            "case",
            "nullif",
            "round",
            "coalesce_tras_otro_termino",
            "json_dentro_de_coalesce",
        ],
    )
    def test_detecta_agregados_reales_sobre_importe(self, fragmento):
        assert _agregados_de_importe(fragmento)

    @pytest.mark.parametrize(
        "fragmento",
        [
            "ayuda_supera_importe",
            "importe_total",
            "SELECT importe",
            "sum(ayuda_equivalente)",
            "SUM(ayuda_supera_importe)",
            "SUM(importe_total)",
            "SELECT importe FROM concesion",
            "avg(ayuda_equivalente), sum(valor_oferta_seleccionada)",
            "SELECT parcial->>'importe' FROM cuarentena",
            "parcial->>'importe'",
            "avg(parcial->>'ayuda_equivalente')",
            "sum(parcial->>'importe_total')",
            "sum(x) FILTER (WHERE importe > 0)",
            "sum(ayuda_supera_importe::int)",
            "sum(importe_adjudicacion)",
            "sum(a.importe_lote) FILTER (WHERE a.representa_al_lote)",
            "max(organo.importe_adjudicacion_vigente)",
            "sum(x) + importe",
        ],
        ids=[
            "columna_real_con_importe_como_sufijo",
            "identificador_distinto_con_importe_como_prefijo",
            "proyeccion_sin_agregar",
            "agregado_sobre_la_columna_correcta",
            "agregado_sobre_columna_con_importe_como_sufijo",
            "agregado_sobre_identificador_distinto",
            "proyeccion_completa_sin_agregar",
            "agregados_legitimos_en_la_misma_linea",
            "json_extraido_sin_agregar_en_select_de_diagnostico",
            "json_extraido_sin_agregar_suelto",
            "agregado_json_sobre_la_clave_correcta",
            "agregado_json_sobre_clave_con_importe_como_prefijo",
            "importe_en_el_filter_fuera_del_argumento",
            "columna_con_importe_como_sufijo_y_cast",
            "otra_columna_que_empieza_por_importe",
            "la_regla_del_lote",
            "el_total_del_organo_que_ya_cuenta_cada_lote_una_vez",
            "importe_tras_el_parentesis_que_cierra",
        ],
    )
    def test_no_marca_falsos_positivos(self, fragmento):
        # El caso que motiva anclar límites de palabra: `ayuda_supera_importe`
        # es una columna real de `concesion`. Sin el ancla, la guarda
        # marcaría código correcto y alguien acabaría desactivándola. Su
        # gemelo en la forma JSON es `parcial->>'importe'` sin agregar --
        # p. ej. en un SELECT de diagnóstico sobre `cuarentena` -- que tiene
        # que seguir pasando con la misma justificación.
        assert not _agregados_de_importe(fragmento)

    # Revisión adversaria (2026-10-18): un espacio ante el paréntesis, más agregados, el
    # nombre entre comillas o con esquema, y el ORDER BY de un agregado de conjunto ordenado.
    @pytest.mark.parametrize("fragmento", [
        "SUM (importe)",
        "sum\n(importe)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY importe)",
        "percentile_disc(0.9) within group (order by c.importe desc)",
        "mode() WITHIN GROUP (ORDER BY importe)",
        "stddev(importe)",
        "stddev_pop(importe)",
        "stddev_samp(importe)",
        "variance(importe)",
        "var_pop(importe)",
        "var_samp(importe)",
        "array_agg(importe)",
        "jsonb_agg(importe)",
        "json_agg(importe)",
        '"sum"(importe)',
        '"SUM" (importe)',
        "pg_catalog.sum(importe)",
        "sum(importe) OVER (PARTITION BY nivel1)",
    ])
    def test_detecta_mas_agregados_y_formas(self, fragmento):
        assert _agregados_de_importe(fragmento)

    @pytest.mark.parametrize("fragmento", [
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY ayuda_equivalente)",
        "mode() WITHIN GROUP (ORDER BY importe_lote)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY x) FILTER (WHERE importe > 0)",
        "array_agg(ayuda_supera_importe)",
        "summary(importe)",
        "maximo(importe)",
        "count(importe)",          # contar no suma dinero (docstring)
    ])
    def test_no_marca_lo_que_no_agrega_importe(self, fragmento):
        assert not _agregados_de_importe(fragmento)

    @pytest.mark.parametrize("fragmento", [
        "sum(importe_adjudicacion)",
        "SUM(a.importe_adjudicacion)",
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY importe_adjudicacion)",
        "sum(DISTINCT v_adjudicacion.importe_adjudicacion)",
        "avg(coalesce(importe_adjudicacion, 0))",
        "sum(importe)",
    ])
    def test_en_los_csv_tambien_detecta_importe_adjudicacion(self, fragmento):
        # C2: en el SQL del prompt y de las referencias, sumar importe_adjudicacion
        # cuenta varias veces cada lote; las migraciones congeladas lo suman en vistas
        # ya sustituidas (0014, 0019, 0020, 0027), así que sólo se mira en los CSV.
        assert _agregados_de_importe(fragmento, con_importe_adjudicacion=True)

    @pytest.mark.parametrize("fragmento", [
        "sum(importe_adjudicacion_vigente)",
        "SELECT importe_adjudicacion FROM v_adjudicacion",
        "sum(importe_lote) FILTER (WHERE importe_adjudicacion > 0)",
    ])
    def test_en_los_csv_deja_lo_que_no_suma_importe_adjudicacion(self, fragmento):
        assert not _agregados_de_importe(fragmento, con_importe_adjudicacion=True)

    def test_fuera_de_los_csv_importe_adjudicacion_no_cuenta(self):
        assert not _agregados_de_importe("sum(importe_adjudicacion)")


#: Los dos CSV que llevan SQL del chat: los ejemplos del prompt y las referencias
#: del evaluador. En ellos tampoco se agrega `importe_adjudicacion` (C2).
CSV_CON_SQL = (
    RAIZ / "src" / "boe_agent" / "datos" / "ejemplos_prompt.csv",
    RAIZ / "src" / "boe_agent" / "datos" / "preguntas_demo.csv",
)


def _ficheros_a_escanear() -> list[Path]:
    """`src/**/*.py` y `migraciones/*.sql`, tal como pide el brief, y desde C2
    `src/boe_agent/datos/*.csv` (los ejemplos del prompt y las referencias del
    evaluador son SQL que el modelo copia) y `despliegue/*.sql`.

    Ninguno de los patrones alcanza `tests/`, así que este propio
    fichero ya queda fuera; se excluye también de forma explícita por si el
    ámbito del escaneo cambia en el futuro y empieza a incluir `tests/`.
    """
    candidatos = (list((RAIZ / "src").rglob("*.py"))
                  + list((RAIZ / "migraciones").glob("*.sql"))
                  + list((RAIZ / "src" / "boe_agent" / "datos").glob("*.csv"))
                  + list((RAIZ / "despliegue").glob("*.sql")))
    return [f for f in candidatos if f.resolve() != Path(__file__).resolve()]


def _infracciones_de(fichero: Path, texto: str) -> list[str]:
    """Los agregados prohibidos de `texto`, leído de `fichero`: en los CSV con SQL
    del chat cuenta también `importe_adjudicacion`."""
    return _agregados_de_importe(texto, con_importe_adjudicacion=fichero in CSV_CON_SQL)


class TestNingunAgregadoEnElRepositorio:
    def test_el_ambito_llega_a_los_csv_y_a_despliegue(self):
        ficheros = {f.relative_to(RAIZ).as_posix() for f in _ficheros_a_escanear()}
        for esperado in ("src/boe_agent/datos/ejemplos_prompt.csv",
                         "src/boe_agent/datos/preguntas_demo.csv",
                         "despliegue/roles_demo.sql",
                         "src/boe_agent/pregunta/instrucciones.py",
                         "migraciones/0001_migracion.sql"):
            assert esperado in ficheros, esperado
        assert {f.relative_to(RAIZ).as_posix() for f in CSV_CON_SQL} == {
            "src/boe_agent/datos/ejemplos_prompt.csv", "src/boe_agent/datos/preguntas_demo.csv"}

    def test_en_los_csv_con_sql_cuenta_importe_adjudicacion_y_en_el_resto_no(self):
        for fichero in CSV_CON_SQL:
            assert _infracciones_de(fichero, "sum(importe_adjudicacion)"), fichero
        # 0014 lo suma en una vista ya sustituida (congelada): fuera de los CSV no cuenta.
        assert not _infracciones_de(RAIZ / "migraciones" / "0014_vistas.sql",
                                    "sum(importe_adjudicacion)")

    def test_ningun_fichero_agrega_sobre_importe(self):
        ficheros = _ficheros_a_escanear()
        # Si no hay ficheros que escanear, el assert de abajo pasa de forma
        # vacía y no prueba nada: mejor fallar con un mensaje claro que dar
        # un verde que solo refleja una ruta mal calculada.
        assert ficheros, "no se encontró ningún fichero .py o .sql que escanear"

        infracciones = {}
        for fichero in ficheros:
            coincidencias = _infracciones_de(fichero, fichero.read_text(encoding="utf-8"))
            if coincidencias:
                infracciones[str(fichero.relative_to(RAIZ))] = coincidencias

        # Hoy este assert pasa trivialmente: la tabla `concesion` todavía no
        # existe en esta rama (la crea otra tarea en paralelo), así que no
        # hay ningún `importe` que agregar todavía. Ese verde no es la
        # verificación de esta guarda -- lo es el canario de
        # `TestElEscanerMismo`, que sí ejercita el escáner contra
        # ocurrencias reales.
        assert infracciones == {}
