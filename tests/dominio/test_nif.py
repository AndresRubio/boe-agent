"""Tests de `boe_agent.dominio.nif`: la única definición de NIF español del
proyecto -- las tres formas, su extracción, y las dos derivadas objetivas
que `postproceso/01-derivadas.md` pide (`forma_juridica`, `es_ute`).

Mismo modelo que `tests/dominio/test_mascara.py` (unidad 5, tarea 1, decisión D6
del PLAN), y las mismas tres tandas -- salvo la segunda, que no aplica
todavía:

- `TestExtraerNif`/`TestExtraccionDeNifParametrizada`/`TestFormaJuridica`/
  `TestEsUte`/`TestTieneFormaDePersonaFisica`: tabla de verdad sobre
  valores sueltos, offline, sin fixture ni base de datos.
- `TestElPatronDeLaMigracionNoSeMueveSinElCodigo`: **la tanda que la
  tarea 1 dejó abierta a propósito**. Su docstring decía que no podía
  existir todavía porque esa tarea no creaba ninguna migración y no había
  ningún patrón SQL contra el que contrastar `boe_agent.dominio.nif` -- inventar
  un equivalente sin nada real que comparar habría sido la guarda
  satisfecha sin la propiedad detrás. `migraciones/0008_entidades.sql`
  es esa migración: su `entidad_nif_es_una_forma_publicada` lleva los
  tres patrones literales, y aquí se comparan contra `DNI`/`NIE`/`CIF`
  leyendo el fichero como texto. Dejarlo sin cerrar habría reabierto el
  hueco exacto del que nació `boe_agent.dominio.mascara`: una CHECK y su
  constante que se separan el día que alguien toca una de las dos.
- `TestConcesionesImportaExtraerNif`: identidad de objeto (`is`), no
  comportamiento -- `boe_agent.parseo.concesiones` tiene que compartir el
  mismo objeto función que `boe_agent.dominio.nif`, no una copia que hoy calcula
  lo mismo. Hoy sólo hay un importador (la propia unidad 5 es la razón de
  ser de esta consolidación: la proyección de entidades, en una tarea
  futura, sería el segundo), pero la propiedad que se vigila es la misma
  que en `test_mascara.py`: un test de comportamiento no puede detectar
  una reimplementación local que hoy da el mismo resultado -- las dos
  copias se comportan igual hasta el día exacto en que divergen.

**Ronda de arreglo 1** (`revision-tarea-1.md`) añadió, sin tocar lo de
arriba: valores de control demostrablemente incorrectos en vez de
correctos por casualidad (M-1); `K`/`L`/`M` como formas de persona física
además de DNI/NIE (M-2); un contrato de normalización explícito y
probado, uniforme entre `forma_juridica`/`es_ute`/`tiene_forma_de_persona_fisica`
(m-3); y una `ValueError` uniforme, en vez de un `IndexError` o un
`False` silencioso, cuando esas tres reciben una cadena vacía (m-4).
"""

import pytest

from boe_agent.dominio import nif
from boe_agent.dominio.nif import es_ute, extraer_nif, forma_juridica, tiene_forma_de_persona_fisica
from tests.apoyo.migracion_texto import (
    literales_de_columna_generada,
    literales_de_constraint,
    ultima_que_define,
)


class TestExtraerNif:
    def test_extrae_el_nif_del_prefijo_de_beneficiario(self):
        assert extraer_nif("J44511038 AGROGANADERIA BELLES Y BELLES SCP") == "J44511038"

    def test_beneficiario_sin_nif_al_principio_devuelve_none(self):
        assert extraer_nif("ASOCIACION SIN NIF RECONOCIBLE EN CABEZA") is None

    def test_nif_mal_digito_de_control_no_se_valida_y_se_acepta(self):
        # El brief prohíbe validar el dígito/letra de control: un NIF mal
        # calculado sigue siendo la clave que publicó la fuente, y
        # rechazarlo perdería el gasto (ver el docstring de `DNI`/`NIE`/`CIF`
        # en `boe_agent.dominio.nif`).
        #
        # Ronda de arreglo 1, M-1: la versión original de este test usaba
        # "12345678Z", y esa letra de control es la CORRECTA -- el
        # algoritmo oficial del DNI es la posición `numero % 23` en esta
        # cadena de 23 letras, y para 12345678 esa posición es Z. Un test
        # que usa una letra de control correcta no puede distinguir un
        # `extraer_nif` que valida de uno que no valida: los dos aceptan
        # ese valor igual. El cálculo va aquí, no sólo en un comentario,
        # para que el siguiente lector no tenga que fiarse de la
        # afirmación -- lo ve fallar si algún día deja de ser cierto.
        letra_correcta = "TRWAGMYFPDXBNJZSQVHLCKE"[12345678 % 23]
        assert letra_correcta == "Z"
        letra_incorrecta = "A"
        assert letra_incorrecta != letra_correcta

        nif_mal_calculado = f"12345678{letra_incorrecta}"
        assert extraer_nif(f"{nif_mal_calculado} NOMBRE CUALQUIERA SL") == nif_mal_calculado

    def test_cadena_vacia_devuelve_none(self):
        # La decisión de esta tarea (única excepción al "es una
        # refactorización, no un cambio de comportamiento" que pide el
        # brief): `_extraer_nif` original hacía `beneficiario.split()[0]`,
        # que lanza `IndexError` sobre una cadena vacía -- a salvo hoy
        # porque `parsear` ya rechaza ese valor antes de llamar. Al
        # hacerse pública, una cadena sin ningún token que mirar se trata
        # igual que una que no empareja ninguna forma: `None`, la misma
        # rama que ya existía, en vez de dejar escapar un `IndexError` que
        # es un detalle de `.split()`, no una decisión de dominio.
        assert extraer_nif("") is None

    def test_cadena_de_solo_espacios_devuelve_none(self):
        assert extraer_nif("   ") is None


class TestExtraccionDeNifParametrizada:
    """Mismos diez casos que `tests/parseo/test_concesiones.py::TestExtraccionDeNifParametrizada`
    (Q-8), pero contra `extraer_nif` directamente y sin pasar por
    `parsear`/la plantilla de registro: la tabla de verdad de una
    consolidación se prueba sobre valores puros, no a través de un
    llamante. Las tres mutaciones que motivaron esos diez casos siguen
    aplicando aquí letra por letra: romper `NIE` (falso negativo, parte
    una entidad), quitar `.upper()` de `extraer_nif` (falso negativo sobre
    minúsculas), y quitar las anclas `^...$` de `CIF` (falso positivo: un
    token más largo que 9 caracteres con forma de CIF se aceptaría entero,
    agrupando dos entidades distintas)."""

    @pytest.mark.parametrize(
        "beneficiario,nif_esperado",
        [
            ("j44511038 agroganaderia belles", "J44511038"),  # minúsculas -> .upper()
            ("X1234567L NIE EJEMPLO", "X1234567L"),  # NIE mayúsculas
            ("x1234567l nie minuscula", "X1234567L"),  # NIE minúsculas
            ("Q2826004J UNIVERSIDAD", "Q2826004J"),  # CIF (Q está en [P-S])
            ("B12345678", "B12345678"),  # beneficiario de una sola palabra
            ("MADRID", None),  # no empareja ninguna forma
            ("B1234567 CORTO SL", None),  # 8 caracteres: le falta uno para CIF
            ("B123456789 LARGO SL", None),  # 10 caracteres: el $ impide el falso positivo
            ("12345678 SIN LETRA", None),  # DNI sin la letra final
            ("T1234567A LETRA_T_NO_CIF", None),  # T queda fuera de [A-HJ-NP-SUVW]
        ],
    )
    def test_extraccion_de_nif(self, beneficiario, nif_esperado):
        assert extraer_nif(beneficiario) == nif_esperado


class TestFormaJuridica:
    """**Integración, I-1: una sola definición, y la que manda es la del
    esquema.**

    Hasta la integración esta función devolvía `nif[0]`, siempre, y la
    columna generada de `migraciones/0008_entidades.sql` devolvía NULL
    fuera de las diecisiete letras de la Orden EHA/451/2008. No era un
    riesgo futuro: **daban respuestas distintas para el mismo NIF**, y la
    diferencia cae justo sobre la población que la decisión O1.3 del
    propietario obliga a **contar** -- `nif IS NOT NULL AND
    forma_juridica IS NULL`. Con la versión de Python, esa cuenta habría
    publicado un cero donde hay gente.

    Se elige la definición del esquema, y `boe_agent.dominio.nif` pasa a ser su
    dueño: `LETRAS_DE_PERSONA_JURIDICA` se escribe **una vez**, y
    `TestLasDiecisieteLetrasDeLaOrdenSeEscribenUnaSolaVez` comprueba
    contra el texto de la migración que la copia de SQL no se ha movido."""

    @pytest.mark.parametrize(
        "nif_valor,forma_esperada",
        [
            ("J44511038", "J"),  # CIF -- sociedad civil
            ("Q2866001G", "Q"),  # CIF -- Cruz Roja, el criterio de aceptación de la unidad
            ("U40262008", "U"),  # CIF -- UTE, medido en vivo (`_medido.md`, Q3)
            # Persona física: NO hay forma jurídica que devolver, y
            # `None` es exactamente el NULL de la columna generada.
            # Ronda de arreglo 1, m-6, **enmendado por la integración**:
            # aquel contrato decía `forma_juridica("12345678Z") == "1"`,
            # "la lectura literal de objetiva, sin interpretación". Lo
            # que la medición demostró es que esa lectura convierte un
            # dígito en una forma jurídica y, peor, hace que la población
            # de O1.3 sea vacía por construcción por el lado de Python.
            ("12345678Z", None),  # DNI
            ("X1234567L", None),  # NIE -- `X` no está entre las diecisiete
            ("K1234567A", None),  # K/L/M: marcadores de persona física (RGAT)
            ("L1234567A", None),
            ("M1234567A", None),
        ],
    )
    def test_solo_las_diecisiete_letras_de_la_orden_son_forma_juridica(
        self, nif_valor, forma_esperada
    ):
        assert forma_juridica(nif_valor) == forma_esperada

    def test_la_poblacion_de_o1_3_no_es_vacia_por_el_lado_de_python(self):
        """La propiedad que de verdad importa, dicha como propiedad y no
        como tres valores: **`forma_juridica` tiene que poder devolver
        `None`**.

        `nif IS NOT NULL AND forma_juridica IS NULL` es la población que
        O1.3 manda contar y publicar. Una implementación que devuelva
        siempre el primer carácter la deja vacía **por construcción**, y
        la cifra publicada sería un cero sin nadie que lo desmienta. Este
        test se pone rojo ante esa implementación, sea cual sea la forma
        en que esté escrita."""
        sin_forma_juridica = [
            valor
            for valor in ("12345678Z", "X1234567L", "K1234567A", "L1234567A", "M1234567A")
            if forma_juridica(valor) is None
        ]
        assert sin_forma_juridica != [], (
            "forma_juridica no devuelve None para ningún NIF de persona "
            "física: la población de O1.3 sería vacía por construcción y su "
            "cuota publicaría un cero donde hay gente"
        )

    def test_normaliza_minusculas_y_espacios_alrededor(self):
        # Ronda de arreglo 1, m-3: antes de esta guarda,
        # forma_juridica("u40262008") daba "u" y forma_juridica(" U40262008")
        # daba " " -- las dos, respuestas que ningún llamante espera de "la
        # letra inicial tal y como la publica la fuente" una vez que esa
        # fuente es, en realidad, la salida ya normalizada de extraer_nif.
        assert forma_juridica("u40262008") == "U"
        assert forma_juridica("  U40262008  ") == "U"

    def test_cadena_vacia_o_en_blanco_lanza_value_error(self):
        # Ronda de arreglo 1, m-4: un NIF ya extraído nunca es vacío
        # (extraer_nif nunca devuelve ""), así que llegar aquí con uno es
        # un error de quien llama -- antes de esta guarda, nif[0] lanzaba
        # IndexError, un detalle de implementación, no una decisión de
        # dominio.
        with pytest.raises(ValueError):
            forma_juridica("")
        with pytest.raises(ValueError):
            forma_juridica("   ")


class TestEsUte:
    @pytest.mark.parametrize(
        "nif_valor,esperado",
        [
            ("U40262008", True),  # UTE real, medido en vivo (`_medido.md`, Q3)
            ("J44511038", False),
            ("Q2866001G", False),
            ("X1234567L", False),
        ],
    )
    def test_es_ute_es_forma_juridica_igual_a_u(self, nif_valor, esperado):
        assert es_ute(nif_valor) is esperado

    def test_normaliza_minusculas(self):
        # es_ute delega en forma_juridica, así que hereda su
        # normalización -- ronda de arreglo 1, m-3. Antes de esa guarda,
        # es_ute("u40262008") daba False: una UTE en minúsculas no era una
        # UTE.
        assert es_ute("u40262008") is True

    def test_cadena_vacia_lanza_value_error(self):
        # Ronda de arreglo 1, m-4: hereda de forma_juridica.
        with pytest.raises(ValueError):
            es_ute("")


class TestTieneFormaDePersonaFisica:
    """Sólo el predicado de FORMA -- pedido por el brief. Ni excepción, ni
    cuarentena, ni base de datos: eso es de otra tarea (D7 del PLAN de la
    unidad 5).

    Ronda de arreglo 1, M-2: además de DNI y NIE, cubre K/L/M -- los tres
    prefijos que la normativa española (Real Decreto 1065/2007, RGAT,
    artículos 19.2 y 20.2, citados en `boe_agent.dominio.nif` junto a las
    constantes `K`/`L`/`M`) reserva a personas físicas fuera de DNI/NIE, y
    que la clase de caracteres de `CIF` (`[A-HJ-NP-SUVW]`, que incluye el
    rango `J-N`) aceptaba de buena fe como si fueran una organización."""

    @pytest.mark.parametrize(
        "nif_valor,esperado",
        [
            ("12345678Z", True),  # DNI
            ("X1234567L", True),  # NIE
            ("Y1234567L", True),  # NIE, prefijo Y
            ("Z1234567L", True),  # NIE, prefijo Z
            # K/L/M, la divergencia exacta que el revisor midió:
            # extraer_nif acepta estos valores de buena fe como si fueran
            # un CIF (K/L/M están dentro de [A-HJ-NP-SUVW]), y antes de
            # esta ronda el predicado respondía False sobre una persona
            # física real.
            ("K1234567A", True),  # persona física: español menor de 14 años
            ("L1234567A", True),  # persona física: español residente en el extranjero
            ("M1234567A", True),  # persona física: extranjero sin NIE
            # El cuerpo de K/L/M es "siete caracteres alfanuméricos", no
            # sólo dígitos (a diferencia de NIE) -- un caso con una letra
            # en medio, que ninguna de las otras formas podría producir,
            # demuestra que el predicado usa la clase de caracteres
            # correcta y no reutiliza por comodidad la de NIE.
            ("M123ABC4Z", True),
            ("J44511038", False),  # CIF
            ("U40262008", False),  # CIF -- una UTE no tiene forma de persona física
            ("Q2866001G", False),  # CIF
            # **Integración, I-3: los tres casos negativos que faltaban.**
            # Ninguno de los `False` de arriba empieza por K, L ni M, así
            # que nada distinguía las tres expresiones citadas al RGAT de
            # un `nif[0] in ("K","L","M")` pelado -- medido: esa
            # sustitución dejaba la suite entera verde. Y no es una
            # mutación de laboratorio: es literalmente
            # `PREFIJOS_NIF_PERSONA_FISICA` de
            # `tests/fixtures/guarda_persona_fisica.py`, o sea el punto
            # exacto en el que dos ramas de esta unidad decían cosas
            # distintas sobre valores que `extraer_nif` produce de verdad.
            #
            # La respuesta es `False`, y es una decisión con criterio: el
            # RGAT exige que el carácter de verificación de un K/L/M sea
            # **alfabético**, así que los tres de abajo -- control
            # numérico -- no tienen forma de K/L/M. Tampoco son un CIF
            # español válido (la Orden EHA/451/2008 no reserva K/L/M a
            # personas jurídicas): son cadenas **malformadas** que la
            # clase de caracteres de `CIF` acepta de buena fe.
            #
            # Por qué `False` no es aquí la respuesta tranquilizadora, que
            # es la pregunta que hay que hacerse: porque ya no es la única
            # red. `forma_juridica` devuelve `None` para los tres
            # (integración, I-1), así que caen en la población que O1.3
            # manda contar en vez de pasar por organización -- eso lo fija
            # `TestUnKLMMalformadoNoPasaPorOrganizacion`, aquí abajo -- y
            # la guarda de fixturas los marca igual por prefijo, a
            # propósito y ahora dicho como decisión
            # (`tests/fixtures/test_poblaciones.py::TestLaGuardaDeFixturasEsMasAnchaAProposito`).
            ("K12345678", False),  # control numérico: el RGAT lo exige alfabético
            ("L00000000", False),
            ("M99999999", False),
        ],
    )
    def test_dni_nie_k_l_m_son_forma_de_persona_fisica_cif_no(self, nif_valor, esperado):
        assert tiene_forma_de_persona_fisica(nif_valor) is esperado

    def test_normaliza_minusculas_y_espacios_alrededor(self):
        # Ronda de arreglo 1, m-3: antes de esta guarda,
        # tiene_forma_de_persona_fisica("x1234567l") daba False -- un NIE
        # en minúsculas no era una persona física.
        assert tiene_forma_de_persona_fisica("x1234567l") is True
        assert tiene_forma_de_persona_fisica("  X1234567L  ") is True

    def test_cadena_vacia_o_en_blanco_lanza_value_error(self):
        # Ronda de arreglo 1, m-4: antes de esta guarda devolvía False en
        # silencio -- la respuesta tranquilizadora, la peor que puede dar
        # un predicado que vigila algo. Ahora es consistente con
        # forma_juridica/es_ute: ValueError.
        with pytest.raises(ValueError):
            tiene_forma_de_persona_fisica("")
        with pytest.raises(ValueError):
            tiene_forma_de_persona_fisica("   ")


class TestUnKLMMalformadoNoPasaPorOrganizacion:
    r"""**Integración, I-3: la discrepancia entre ramas, cerrada por la
    propiedad y no por la etiqueta.**

    `K12345678`, `L00000000` y `M99999999` son los tres valores donde
    `construccion/unidad-5` y `u5/fixturas` decían cosas distintas:
    *organización* para el predicado de `boe_agent.dominio.nif` (su control es
    numérico, así que no emparejan `K`/`L`/`M`, que exigen control
    alfabético según el RGAT) y *sospechoso* para la guarda de fixturas
    (que mira sólo el prefijo). `extraer_nif` los produce de verdad -- los
    acepta como si fueran un CIF, porque `[A-HJ-NP-SUVW]` incluye el
    tramo `J-N`.

    Lo que cierra la discrepancia no es elegir una de las dos etiquetas,
    es que **ninguna de las dos los deja pasar por organización**:

    - `forma_juridica` devuelve `None` para los tres, así que entran en
      `nif IS NOT NULL AND forma_juridica IS NULL` -- la población que
      O1.3 manda contar y publicar -- en vez de contarse como una
      organización con forma jurídica `K`;
    - y la guarda de fixturas los marca por prefijo, a propósito.

    Es decir: la respuesta `False` del predicado ya no es *la respuesta
    tranquilizadora*, porque no es la única red. Antes de I-1 sí lo era."""

    _MALFORMADOS = ("K12345678", "L00000000", "M99999999")

    @pytest.mark.parametrize("valor", _MALFORMADOS)
    def test_extraer_nif_los_produce_de_verdad(self, valor):
        """La premisa, comprobada y no supuesta: si `extraer_nif` no los
        publicara, todo lo de abajo sería una discusión sobre valores
        inalcanzables -- y este proyecto ya tuvo una rama que ninguna
        población alcanzaba y que pasaba todas las pruebas sin existir."""
        assert extraer_nif(f"{valor} NOMBRE FABRICADO APELLIDO") == valor

    @pytest.mark.parametrize("valor", _MALFORMADOS)
    def test_no_tienen_forma_juridica_asi_que_caen_en_la_poblacion_de_o1_3(self, valor):
        assert forma_juridica(valor) is None

    @pytest.mark.parametrize("valor", _MALFORMADOS)
    def test_y_por_tanto_tampoco_son_una_ute(self, valor):
        assert es_ute(valor) is False


class TestElAnclaFinalEsLaDePosixYNoLaDePython:
    r"""**Integración, I-2/I-7.** En Python `$` empareja al final de la
    cadena **o justo antes de un salto de línea final**; el `$` de POSIX
    que usa el `~` de PostgreSQL, no. Con los tres patrones terminados en
    `$`, `boe_agent.dominio.nif` aceptaba `'Q2866001G\n'` y
    `entidad_nif_es_una_forma_publicada` lo rechazaba: una divergencia
    entre "la única definición de NIF del proyecto" y el esquema que dice
    espejarla, que es **la forma exacta del peor Crítico de la unidad 4**
    (el espejo en Python de una CHECK discrepando de la CHECK real; allí
    abortó una ventana entera, para siempre, en cada reintento).

    El ancla correcta es `\Z`, que en Python empareja **sólo** al final de
    la cadena, igual que el `$` de POSIX sin `newline-sensitive matching`.

    **Por qué es el nivel de la constante y no el de `extraer_nif`.**
    `extraer_nif` parte de `beneficiario.split()[0]` y `.split()` corta
    por espacios en blanco, así que por esa vía el primer token no puede
    llevar un `\n` -- el atenuante está medido y **no cierra el hueco**,
    porque las seis expresiones son **públicas** y
    `tests/db/test_entidades_esquema.py::_es_forma_publicada` las usa
    directamente como oráculo contra el esquema. La divergencia vive en la
    constante, que es donde se propaga; aquí se fija en la constante.

    Las seis, no las tres: `K`/`L`/`M` tenían el mismo ancla y el mismo
    problema."""

    _PATRONES = ("DNI", "NIE", "CIF", "K", "L", "M")

    @pytest.mark.parametrize(
        "valor",
        [
            "Q2866001G\n",  # CIF: el valor exacto que la ronda 1 de la tarea 2 midió
            "12345678Z\n",  # DNI
            "X1234567L\n",  # NIE
            "K1234567A\n",  # K: persona física
            "L1234567A\n",  # L
            "M1234567A\n",  # M
        ],
    )
    def test_ninguna_de_las_seis_formas_empareja_con_un_salto_de_linea_final(self, valor):
        emparejan = [
            nombre for nombre in self._PATRONES if getattr(nif, nombre).match(valor)
        ]
        assert emparejan == [], (
            f"{valor!r} empareja {emparejan} en Python, y el `~` de POSIX lo "
            f"rechaza: el ancla final tiene que ser `\\Z`, no `$`"
        )

    def test_las_seis_expresiones_terminan_en_la_misma_ancla(self):
        """La propiedad, no los seis casos. Un patrón nuevo que naciera
        con `$` volvería a abrir el hueco sin que ninguno de los valores
        de arriba lo viera."""
        con_ancla_de_python = [
            nombre
            for nombre in self._PATRONES
            if not getattr(nif, nombre).pattern.endswith(r"\Z")
        ]
        assert con_ancla_de_python == [], (
            f"{con_ancla_de_python} no terminan en `\\Z`: el `$` de Python "
            f"empareja antes de un salto de línea final y el de POSIX no"
        )


#: El nombre de la CHECK que dice llevar los mismos patrones que este
#: módulo. **El nombre de la restricción y no el del fichero**: el fichero
#: puede cambiar de número y la restricción sigue siendo la misma atadura
#: (revisión de dientes, m-3).
_CONSTRAINT_DE_NIF = "entidad_nif_es_una_forma_publicada"


#: La migración que declara esa CHECK **hoy**, buscada por el nombre de la
#: restricción y no por el del fichero. Aquí había un
#: `@pytest.mark.skipif(ruta("0008_entidades.sql") is None)`, y renombrar la
#: migración dejaba los cuatro tests de esta clase en `skip` con código de
#: salida 0 (revisión de dientes, m-3): una atadura que deja de vigilar sin
#: un solo rojo, justo la que existe porque "una CHECK y su constante se
#: separan el día que alguien toque una de las dos".
def _sql_de_la_migracion_de_nif() -> str:
    return ultima_que_define(_CONSTRAINT_DE_NIF).read_text(encoding="utf-8")


class TestElPatronDeLaMigracionNoSeMueveSinElCodigo:
    """El equivalente exacto de
    `tests/dominio/test_mascara.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo`,
    para la otra definición consolidada de esta unidad.

    `migraciones/0008_entidades.sql` dice, en el comentario de
    `entidad_nif_es_una_forma_publicada`, que sus tres patrones son
    "literalmente los tres patrones de `boe_agent.dominio.nif`". Esta clase lo
    comprueba en vez de creérselo: lee el `.sql` como texto y compara.
    Una migración aplicada no se puede editar -- el runner verifica su
    checksum -- pero nada impide que la siguiente ensanche o estreche uno
    de los tres sin que `DNI`/`NIE`/`CIF` se muevan con ella, que es
    exactamente la forma en la que este proyecto se ganó el Critical de la
    máscara.

    Que la CHECK **exista** importa por sí misma, no sólo por la simetría:
    es lo que convierte "nunca se fabrica un NIF" de promesa en
    restricción. Sin ella, un cubo sintético (`'SIN-NIF-31'`) cabría en
    `entidad.nif`, y ése es precisamente el valor con forma de clave
    publicada que nadie publicó que la decisión O2 prohíbe crear.

    **Ronda de arreglo 1 (C1)**: el recorte del cuerpo de la restricción
    lo hace ahora `tests/migracion_texto`, que quita los comentarios antes
    de mirar. La primera versión de esta clase leía el texto crudo, y con
    él la guarda se podía satisfacer con un comentario: retirar la forma
    de DNI de la CHECK y dejarla **citada** un par de líneas más abajo
    dejaba los dos tests en verde. Es literalmente el defecto que
    `boe_agent.dominio.mascara` existe para no repetir, y estaba escrito en el
    mismo commit que su arreglo en el fichero de al lado.

    **Ronda de arreglo 1 (M1)**: y esto sigue sin ser suficiente por sí
    solo. Una alternativa añadida a la CHECK que **no sea un patrón**
    -- `OR nif LIKE 'BDNS:%'` -- no la ve ningún test de texto que compare
    patrones, y mete en `entidad.nif` justo el valor fabricado que la
    migración nombra como prohibido. Lo que cierra ese hueco es
    `tests/db/test_entidades_esquema.py::TestDefinicionDeLaCheckDeNif`, que
    lee `pg_get_constraintdef` del catálogo y exige que la definición
    tenga **exactamente cuatro átomos**, sea cual sea su sintaxis, más
    `TestEntidadNifAceptaExactamenteLoQueLaFuentePublica`, que compara
    contra el oráculo qué acepta de verdad. Los tres se necesitan: éste es
    el único que se pone rojo **sin Postgres**, y por eso se conserva.

    No necesita Postgres: es una comparación de textos."""

    def test_la_check_lleva_exactamente_los_tres_patrones_del_modulo(self):
        sql = _sql_de_la_migracion_de_nif()
        patrones = literales_de_constraint(sql, _CONSTRAINT_DE_NIF)
        assert set(patrones) == {nif.CIF.pattern, nif.DNI.pattern, nif.NIE.pattern}, (
            f"{_CONSTRAINT_DE_NIF} lleva {patrones}, pero boe_agent.dominio.nif define "
            f"CIF={nif.CIF.pattern!r}, DNI={nif.DNI.pattern!r}, "
            f"NIE={nif.NIE.pattern!r}: el esquema y la única definición de NIF "
            f"del proyecto ya no coinciden"
        )

    def test_las_diecisiete_letras_de_la_orden_se_escriben_una_sola_vez(self):
        """**Integración, I-1.** La misma verdad estaba escrita dos veces
        -- `boe_agent.dominio.nif.forma_juridica` devolvía `nif[0]` siempre, y la
        columna generada `entidad.forma_juridica` devuelve NULL fuera de
        las diecisiete letras de la Orden EHA/451/2008 -- y las dos copias
        **ya discrepaban**: `forma_juridica("K1234567A")` daba `"K"` en
        Python y NULL en la base.

        Ahora la definición vive en `LETRAS_DE_PERSONA_JURIDICA` y la
        columna generada es la copia que no se puede evitar (una columna
        generada no puede llamar a Python). Este test las compara como
        **texto**, no por comportamiento, y esa elección es el punto
        entero: *un test de comportamiento no puede detectar una
        duplicación*, porque dos copias se comportan igual hasta el día
        exacto en que divergen.

        Es el mismo instrumento que
        `test_la_check_lleva_exactamente_los_tres_patrones_del_modulo` y
        que `tests/dominio/test_mascara.py`, sobre la otra clase de sitio donde
        una copia se esconde: una columna generada en vez de una CHECK."""
        sql = _sql_de_la_migracion_de_nif()
        letras = literales_de_columna_generada(sql, "forma_juridica")
        assert set(letras) == set(nif.LETRAS_DE_PERSONA_JURIDICA), (
            f"la columna generada entidad.forma_juridica lleva "
            f"{sorted(set(letras))}, pero boe_agent.dominio.nif define "
            f"LETRAS_DE_PERSONA_JURIDICA="
            f"{sorted(nif.LETRAS_DE_PERSONA_JURIDICA)}: el esquema y la única "
            f"definición de forma jurídica del proyecto ya no coinciden"
        )

    def test_no_hay_ninguna_letra_repetida_ni_de_mas_en_la_columna_generada(self):
        """Diecisiete literales, ni uno más. `set(...)` por sí solo no ve
        una letra duplicada ni un literal de otra naturaleza metido en la
        misma expresión (`WHEN left(nif,1) = 'K' THEN 'Q'`), y las dos
        cosas cambiarían lo que la columna devuelve sin mover el conjunto.

        No es una red completa: una expresión que no use literales
        (`WHEN ascii(left(nif,1)) BETWEEN 65 AND 74`) sería invisible para
        cualquier test de texto. Esa la cierra
        `tests/db/test_entidades_esquema.py::TestFormaJuridicaSoloParaPersonasJuridicas`,
        que lo mide contra una Postgres de verdad, barriendo las 36
        iniciales. Se dice para que nadie confunda una con la otra."""
        sql = _sql_de_la_migracion_de_nif()
        letras = literales_de_columna_generada(sql, "forma_juridica")
        assert len(letras) == len(nif.LETRAS_DE_PERSONA_JURIDICA) == 17

    def test_no_hay_ningun_literal_de_mas_en_la_check(self):
        """Las tres, ni una más. `literales_de_constraint` devuelve
        **todas** las cadenas del cuerpo de la restricción, no sólo las
        que van detrás de un `~`: así un cuarto literal metido con
        cualquier otro operador (`LIKE`, `= ANY`, `IN`) también sale aquí.

        No es una red completa -- una alternativa sin ningún literal
        (`OR length(nif) = 42`) seguiría siendo invisible para un test de
        texto --, y ésa la cierra `TestDefinicionDeLaCheckDeNif` leyendo
        el catálogo. Se dice para que nadie confunda esta comprobación con
        aquélla."""
        sql = _sql_de_la_migracion_de_nif()
        assert len(literales_de_constraint(sql, _CONSTRAINT_DE_NIF)) == 3


class TestConcesionesImportaExtraerNif:
    """La pieza que un test de comportamiento no puede cubrir (ver el
    docstring del módulo): identidad de objeto, no equivalencia de
    resultado. Romper esto a propósito -- sustituir la importación en
    `parseo/concesiones.py` por una reimplementación local que hoy calcula
    exactamente lo mismo -- deja cada test de arriba en verde y sólo éste
    en rojo; es la comprobación que existe precisamente para ese caso."""

    def test_concesiones_importa_extraer_nif(self):
        import boe_agent.parseo.concesiones as concesiones

        assert concesiones._extraer_nif is nif.extraer_nif
