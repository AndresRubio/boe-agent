"""Guarda de CI: ningún agregado del código o de las migraciones suma,
promedia o toma el máximo/mínimo de `importe`.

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

Límite conocido y deliberado: el escáner no resuelve alias de columna
definidos en un CTE (`WITH x AS (SELECT importe AS total_bruto ...) SELECT
sum(total_bruto) ...` se colaría). Cubrir eso exigiría analizar SQL de
verdad, no buscar un patrón de texto, y eso es una herramienta distinta.
"""

import re
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent

# (sum|avg|min|max) seguido -- con o sin espacio o salto de línea de por
# medio, y con como mucho un paréntesis extra de agrupación (el que trae un
# cast: `SUM((...)::numeric)`) -- de una de dos formas del operando:
#
#   1. Columna plana, con calificador opcional (`concesion.`, `c.`, incluso
#      varios: `esquema.concesion.`) e `importe` como palabra completa. El
#      ancla `\b` final es lo que impide que `importe_total` (un
#      identificador distinto) cuele como agregado sobre `importe`, y el
#      hecho de que `importe` tenga que llegar pegada al paréntesis (o al
#      calificador) es lo que impide que `ayuda_supera_importe` -- columna
#      real de la tabla `concesion`, que contiene "importe" como sufijo --
#      cuele por no anclar dónde puede empezar el nombre de columna.
#   2. Extraída de una columna `jsonb` con `->` o `->>`, p. ej.
#      `parcial->>'importe'`: la comilla de cierre en `'importe'` hace de
#      ancla, así que `'importe_total'` no matchea por la misma razón que
#      `importe_total` no lo hace en la forma plana.
#
# `total` no está en la alternancia: no es una función de agregado SQL, y
# una rama que nunca puede acertar en código real solo añade superficie
# para un falso positivo el día que alguien nombre una columna o variable
# `total(...)`.
PATRON_AGREGADO_SOBRE_IMPORTE = re.compile(
    r"\b(?:sum|avg|min|max)\s*\(\s*\(?\s*(?:"
    r"(?:\w+\.)*importe\b"
    r"|"
    r"\w+(?:\.\w+)*\s*->>?\s*'importe'"
    r")",
    re.IGNORECASE,
)


def _agregados_de_importe(texto: str) -> list[str]:
    """Aplica el escáner a `texto` y devuelve las coincidencias encontradas.

    Es la única pieza de lógica que existe para esta guarda: si su expresión
    regular está rota, el repositorio se declara limpio para siempre y nadie
    se entera -- exactamente el defecto que este proyecto lleva catorce
    instancias registradas persiguiendo. Por eso `TestElEscanerMismo` la
    ejercita a fondo, con positivos y negativos reales, antes de que
    `TestNingunAgregadoEnElRepositorio` la use contra el repositorio.
    """
    return PATRON_AGREGADO_SOBRE_IMPORTE.findall(texto)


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


def _ficheros_a_escanear() -> list[Path]:
    """`src/**/*.py` y `migraciones/*.sql`, tal como pide el brief.

    Ninguno de los dos patrones alcanza `tests/`, así que este propio
    fichero ya queda fuera; se excluye también de forma explícita por si el
    ámbito del escaneo cambia en el futuro y empieza a incluir `tests/`.
    """
    candidatos = list((RAIZ / "src").rglob("*.py")) + list(
        (RAIZ / "migraciones").glob("*.sql")
    )
    return [f for f in candidatos if f.resolve() != Path(__file__).resolve()]


class TestNingunAgregadoEnElRepositorio:
    def test_ningun_fichero_agrega_sobre_importe(self):
        ficheros = _ficheros_a_escanear()
        # Si no hay ficheros que escanear, el assert de abajo pasa de forma
        # vacía y no prueba nada: mejor fallar con un mensaje claro que dar
        # un verde que solo refleja una ruta mal calculada.
        assert ficheros, "no se encontró ningún fichero .py o .sql que escanear"

        infracciones = {}
        for fichero in ficheros:
            coincidencias = _agregados_de_importe(fichero.read_text(encoding="utf-8"))
            if coincidencias:
                infracciones[str(fichero.relative_to(RAIZ))] = coincidencias

        # Hoy este assert pasa trivialmente: la tabla `concesion` todavía no
        # existe en esta rama (la crea otra tarea en paralelo), así que no
        # hay ningún `importe` que agregar todavía. Ese verde no es la
        # verificación de esta guarda -- lo es el canario de
        # `TestElEscanerMismo`, que sí ejercita el escáner contra
        # ocurrencias reales.
        assert infracciones == {}
