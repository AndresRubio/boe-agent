"""Tests del parser puro de concesiones: L0 (registro crudo) -> L1.

Ninguno de estos tests toca red ni Postgres -- `parsear` e
`indice_de_instrumentos` son funciones puras sobre diccionarios y listas.
Por eso no llevan `@pytest.mark.db` ni `@pytest.mark.red`.

Usa los fixtures reales de `tests/fixtures/concesiones_2026-09-03.json`
(600 registros, 291 de organización, 309 personas físicas sintéticas -- ver
`tests/fixtures/README.md`) y `tests/fixtures/instrumentos.json` (la
taxonomía real de seis instrumentos).
"""

import copy
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import get_args, get_type_hints

import pytest

from tests.apoyo.migracion_texto import sin_comentarios

from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.fuentes.bdns import es_persona_fisica
from boe_agent.parseo.concesiones import (
    INVARIANTE_CAMPO_AUSENTE,
    INVARIANTE_FECHA,
    INVARIANTE_INSTRUMENTO,
    INVARIANTE_TIPO,
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    INVARIANTES,
    PARSER_VERSION,
    Concesion,
    PersonaFisicaEnL1,
    RegistroEnCuarentena,
    TaxonomiaInstrumentosVacia,
    indice_de_instrumentos,
    parsear,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _cargar(nombre: str):
    return json.loads((FIXTURES / f"{nombre}.json").read_bytes().decode("utf-8"))


def _instrumentos() -> dict[str, int]:
    filas = [(t["id"], t["descripcion"]) for t in _cargar("instrumentos")]
    return indice_de_instrumentos(filas)


def _registros_del_dia() -> list[dict]:
    return _cargar("concesiones_2026-09-03")["registros"]


def _organizaciones() -> list[dict]:
    # Revisión, Q-11 (Minor): usa el predicado real (`es_persona_fisica`,
    # de `fuentes.bdns`), no una reimplementación propia. La versión
    # anterior (`str(r["beneficiario"]).startswith("*")`) le faltaba el
    # `.strip()` que el predicado real sí tiene -- hoy da la misma
    # partición 291/309 sobre este fixture, pero las cifras que varios
    # tests afirman tienen que salir del mismo predicado que está bajo
    # prueba, no de una copia que podría divergir el día que la fuente
    # traiga un espacio delante de la máscara.
    return [r for r in _registros_del_dia() if not es_persona_fisica(r)]


def _personas_fisicas() -> list[dict]:
    return [r for r in _registros_del_dia() if es_persona_fisica(r)]


def _plantilla() -> dict:
    """Un registro real de organización, copiado, para fabricar variantes
    de un solo campo sin retipear los diecinueve campos a mano en cada
    test."""
    return copy.deepcopy(_organizaciones()[0])


def _ruta_migracion_concesion() -> Path | None:
    """Localiza `migraciones/0007_l1_concesiones.sql` en la raíz de este
    repositorio. Devuelve `None` si no está ahí.

    Unidad 4, limpieza de integración: hasta este arreglo, esta función
    rastreaba además cualquier worktree hermano bajo `.worktrees/` y el
    checkout principal -- necesario cuando esto se escribió, porque la
    migración vivía todavía en la rama paralela `u4/esquema` y no en la
    propia. Ya está fusionada en esta misma rama (`u4/limpieza`), así que
    ese rastreo sobra: mirar el árbol de trabajo de OTRO checkout para
    decidir si la atadura de ESTE pasa sería exactamente la clase de
    acoplamiento entre worktrees que N-2 (ronda 4) ya señaló como
    indeseable, sólo que sin la excusa de la rama paralela que lo motivó.
    Un único candidato, y nada de recorrer directorios ajenos.

    No relaja nada de lo que las rondas anteriores fijaron -- si el
    fichero no está en la raíz de este repo, sigue siendo `None`, y las
    tres tanda que lo usan siguen respondiendo con `pytest.fail`, nunca
    `skip` (Q-4): un `skip` aquí degradaría a verde justo en el momento en
    que `Concesion` y `concesion` más necesitan poder divergir de forma
    visible."""
    raiz_repo = Path(__file__).resolve().parents[2]
    candidata = raiz_repo / "migraciones" / "0007_l1_concesiones.sql"
    if candidata.is_file():
        return candidata
    return None


def _valores_de_invariante_en_migracion(sql: str) -> frozenset[str]:
    """Los literales del `CHECK cuarentena_invariante_valido` (tabla
    `cuarentena`, misma migración): el conjunto cerrado de valores que
    Postgres acepta en `cuarentena.invariante`. Localiza el bloque
    contando paréntesis -- igual que `_columnas_de_tabla` -- y extrae las
    cadenas entre comillas simples de dentro.

    Unidad 5, ronda de arreglo 1 (C1): el SQL pasa antes por
    `migracion_texto.sin_comentarios`. Estas tres ataduras leían el texto
    crudo, igual que las de `test_mascara.py`/`test_nif.py`, así que un
    comentario que citase uno de los valores del conjunto cerrado -- o una
    columna -- se contaba como si fuera esquema. Hoy ninguna migración lo
    hace; el arreglo es para que siga sin importar mañana, y para que la
    lógica viva en un solo sitio."""
    sql = sin_comentarios(sql)
    marca = "CONSTRAINT cuarentena_invariante_valido"
    inicio = sql.index(marca)
    inicio_parentesis = sql.index("(", inicio)
    profundidad = 0
    fin = inicio_parentesis
    for fin in range(inicio_parentesis, len(sql)):
        caracter = sql[fin]
        if caracter == "(":
            profundidad += 1
        elif caracter == ")":
            profundidad -= 1
            if profundidad == 0:
                break
    cuerpo = sql[inicio_parentesis : fin + 1]
    return frozenset(re.findall(r"'([^']*)'", cuerpo))


def _columnas_con_nulabilidad(sql: str, tabla: str) -> dict[str, bool]:
    """`{columna: es_not_null}` del `CREATE TABLE {tabla} (...)` dentro de
    `sql`, sin necesidad de Postgres: encuentra el bloque completo
    contando paréntesis (hay `CHECK (...)` anidados dentro), y de cada
    línea que no sea comentario ni empiece por una palabra clave de
    restricción (`CONSTRAINT`/`CHECK`/`UNIQUE`, todas en mayúsculas en
    este fichero, así que ya quedan fuera de `[a-z_]`) toma el primer
    identificador y comprueba si `NOT NULL` aparece en la parte de código
    de esa línea -- **antes** de cualquier comentario `--`, para que un
    comentario que mencionase "NOT NULL" sobre una columna nullable no
    la marque como obligatoria por accidente.

    Revisión, Q-5: la atadura con la migración comparaba sólo nombres; el
    docstring de `Concesion` promete que ata también la nulabilidad. Esta
    función es la pieza que faltaba para que esa promesa sea cierta.

    Unidad 5, ronda de arreglo 2 (Menor 1): el SQL pasa primero por
    `migracion_texto.sin_comentarios`. El recorte por CONTEO DE PARÉNTESIS
    se hacía sobre el texto crudo, y eso lo rompía en las dos direcciones,
    las dos medidas sobre `0007` real:

      - **falso rojo**: un comentario que cita la cabecera de la tabla
        (`-- ... CREATE TABLE concesion ( ... )`) secuestra el `index` y la
        atadura pasa de 27 columnas a **0**;
      - **falso verde**: un paréntesis de cierre suelto en prosa normal
        (`-- Nota: ver el apartado c) de 05-scope-rules.md.`) cierra el
        recuento antes de tiempo, la atadura pasa a 19 columnas y las 8
        que van detrás -- `tiene_proyecto` entre ellas -- **desaparecen sin
        que nada se ponga rojo**.

    Es la misma vulnerabilidad que el Crítico de la unidad 5 (un
    comentario derrota una guarda de texto), y era el cuarto gemelo que la
    consolidación de `migracion_texto` había dejado fuera. El `split("--")`
    por línea de más abajo se conserva: ya no hace falta para esto, pero
    sigue siendo cierto lo que dice y no cuesta nada."""
    sql = sin_comentarios(sql)
    inicio = sql.index(f"CREATE TABLE {tabla} (")
    inicio_parentesis = sql.index("(", inicio)
    profundidad = 0
    fin = inicio_parentesis
    for fin in range(inicio_parentesis, len(sql)):
        caracter = sql[fin]
        if caracter == "(":
            profundidad += 1
        elif caracter == ")":
            profundidad -= 1
            if profundidad == 0:
                break
    cuerpo = sql[inicio_parentesis + 1 : fin]

    columnas: dict[str, bool] = {}
    for linea in cuerpo.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("--"):
            continue
        coincidencia = re.match(r"^([a-z_][a-z0-9_]*)\s+\S", linea)
        if not coincidencia:
            continue
        codigo = linea.split("--", 1)[0]
        columnas[coincidencia.group(1)] = "NOT NULL" in codigo
    return columnas


def _columnas_de_tabla(sql: str, tabla: str) -> set[str]:
    """Sólo los nombres -- ver `_columnas_con_nulabilidad` para la
    nulabilidad de cada uno."""
    return set(_columnas_con_nulabilidad(sql, tabla))


#: Las columnas de linaje que `concesion` comparte con el resto de tablas
#: versionadas del proyecto (`05-versionado.md`): no son parte del dominio
#: de una concesión, así que no tienen contrapartida en `Concesion`.
_COLUMNAS_DE_LINAJE = frozenset(
    {
        "version_id",
        "valid_from",
        "valid_to",
        "ingested_at",
        "source_url",
        "parser_version",
    }
)


class TestConstantes:
    def test_parser_version(self):
        assert PARSER_VERSION == "concesiones_l1/1"

    def test_invariantes_son_las_cinco_documentadas(self):
        # Nota (revisión, Q-2): esto es X == X -- INVARIANTES está
        # definido en el módulo como exactamente este frozenset de estas
        # cinco constantes, así que la aserción pasa sean cuales sean los
        # valores reales de las cadenas. Fija sólo que las CINCO
        # constantes son miembros de INVARIANTES (una comprobación
        # estructural útil: nadie olvidó añadir una a la lista), no que
        # sus valores de texto sean los correctos -- eso lo ata
        # `TestInvariantesCoincidenConLaMigracion` contra la fuente de
        # verdad externa (la migración), como debe ser.
        #
        # Ronda 3: `INVARIANTE_VALOR_FUERA_DE_RANGO` se añadió al quinto
        # invariante que la migración exige (`cuarentena_invariante_valido`)
        # para distinguir "el campo está pero su valor es inválido" de
        # "el campo no está" -- ver `parsear` y el criterio en su docstring.
        assert INVARIANTES == frozenset(
            {
                INVARIANTE_INSTRUMENTO,
                INVARIANTE_CAMPO_AUSENTE,
                INVARIANTE_TIPO,
                INVARIANTE_FECHA,
                INVARIANTE_VALOR_FUERA_DE_RANGO,
            }
        )


class TestIndiceDeInstrumentos:
    def test_normaliza_casefold_y_colapsa_espacios(self):
        indice = indice_de_instrumentos(
            [(1, "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "), (4, "GARANTÍA")]
        )
        assert indice["subvención y entrega dineraria sin contraprestación"] == 1
        assert indice["garantía"] == 4

    def test_misma_descripcion_repetida_no_es_colision(self):
        indice = indice_de_instrumentos([(1, "GARANTÍA"), (1, "GARANTÍA")])
        assert indice == {"garantía": 1}

    def test_dos_descripciones_distintas_que_normalizan_igual_lanza_value_error(self):
        with pytest.raises(ValueError):
            indice_de_instrumentos([(1, "Subvención  Y Entrega"), (2, "SUBVENCIÓN Y ENTREGA")])

    def test_cero_filas_no_produce_un_indice_vacio_sino_un_error(self):
        """Unidad 6, C-42. Un índice vacío no empareja con nada, así que
        **todo** registro saldría `INVARIANTE_INSTRUMENTO`: el día entero
        a cuarentena y `concesion` sin una fila. El constructor es el
        único sitio por el que hay que pasar para tener un índice, venga
        de donde venga la lista, así que la guarda vive aquí."""
        with pytest.raises(TaxonomiaInstrumentosVacia) as excinfo:
            indice_de_instrumentos([])

        mensaje = str(excinfo.value)
        assert "instrumentos" in mensaje
        # Es un error de OPERACIÓN: el mensaje dice qué hay que correr.
        assert "taxonomias" in mensaje

    def test_control_positivo_una_sola_fila_sigue_construyendo_indice(self):
        """El control positivo: la guarda mira "cero filas", no "pocas"."""
        assert indice_de_instrumentos([(4, "GARANTÍA")]) == {"garantía": 4}


class TestLaTrampaDelEmparejamiento:
    """El test que ata la trampa (b) del brief: BDNS trae 'y' minúscula y
    espacio final en `instrumento`; la taxonomía trae 'Y' mayúscula sin ese
    espacio. Un `==` sobre el texto crudo empareja solo las `GARANTÍA`
    (coinciden letra por letra) y falla en silencio sobre el resto.

    Medido sobre el fixture real (no los números aproximados del brief):
    de los 291 registros de organización, 289 traen el `instrumento` de
    SUBVENCIÓN y 2 traen GARANTÍA (el tercer GARANTÍA de las 3 totales del
    día es uno de los 309 registros sintéticos de persona física, fuera de
    este recuento)."""

    def test_las_291_organizaciones_emparejan_y_ninguna_va_a_cuarentena(self):
        instrumentos = _instrumentos()
        orgs = _organizaciones()
        assert len(orgs) == 291

        resultados = [parsear(r, instrumentos=instrumentos) for r in orgs]

        cuarentenas = [r for r in resultados if isinstance(r, RegistroEnCuarentena)]
        assert cuarentenas == []
        assert all(isinstance(r, Concesion) for r in resultados)

        con_instrumento_1 = sum(1 for r in resultados if r.instrumento == 1)
        con_instrumento_4 = sum(1 for r in resultados if r.instrumento == 4)
        assert con_instrumento_1 == 289
        assert con_instrumento_4 == 2
        assert con_instrumento_1 + con_instrumento_4 == 291

    def test_instrumento_raw_conserva_el_texto_sin_normalizar(self):
        # Revisión, Q-10 (Minor), nuevo test -- no toca el de arriba, que
        # el revisor pidió no tocar. `instrumento_raw` existe para poder
        # auditar qué publicó BDNS exactamente (la 'y' minúscula, el
        # espacio final) cuando el emparejamiento se discuta; verificado
        # por mutación, normalizar antes de guardarlo deja la tanda en
        # verde porque nada comprobaba el "sin normalizar".
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.instrumento_raw == "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN "
        assert "y" in resultado.instrumento_raw  # 'y' minúscula, no normalizada a 'Y'
        assert resultado.instrumento_raw.endswith(" ")  # el espacio final tampoco se recorta


class TestPersonaFisica:
    def test_las_309_personas_fisicas_lanzan_y_ninguna_se_pone_en_cuarentena(self):
        instrumentos = _instrumentos()
        personas = _personas_fisicas()
        assert len(personas) == 309
        for registro in personas:
            with pytest.raises(PersonaFisicaEnL1):
                parsear(registro, instrumentos=instrumentos)

    def test_persona_fisica_en_l1_es_un_error_ingesta_y_lleva_contexto(self):
        assert issubclass(PersonaFisicaEnL1, ErrorIngesta)
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "***1234** PERSONA SINTETICA 001"
        registro["id"] = 900000001
        registro["fechaConcesion"] = "2026-09-03"
        with pytest.raises(PersonaFisicaEnL1) as exc_info:
            parsear(registro, instrumentos=instrumentos)
        mensaje = str(exc_info.value)
        assert "900000001" in mensaje
        assert "2026-09-03" in mensaje

    def test_persona_fisica_con_un_campo_obligatorio_ademas_ausente_lanza_igualmente(self):
        # Revisión, Q-6 (Important): el orden actual (persona física antes
        # que el bucle de campos obligatorios) es correcto, pero nada lo
        # sostenía -- verificado por mutación: mover el bucle de
        # _CAMPOS_OBLIGATORIOS delante del `if es_persona_fisica(...)`
        # deja la tanda en 39 passed, y un registro enmascarado al que
        # además le falta un campo obligatorio vuelve como
        # RegistroEnCuarentena en vez de lanzar -- la Global Constraint 1
        # rota (una fila de cuarentena de una persona física) con la
        # tanda entera en verde. Los 309 enmascarados del fixture están
        # todos bien formados, así que el test de arriba no lo ve.
        instrumentos = _instrumentos()
        registro = copy.deepcopy(_personas_fisicas()[0])
        del registro["codConcesion"]

        with pytest.raises(PersonaFisicaEnL1):
            parsear(registro, instrumentos=instrumentos)


class TestBeneficiarioConAsteriscoNoInicial:
    """Ronda de revisión posterior a la limpieza de integración: el
    Critical C-1 que abrió la revisión del almacén (`db/concesiones_versionadas.py`), en
    paralelo. `es_persona_fisica` (`fuentes/bdns.py`) sólo mira el
    PREFIJO -- `beneficiario.strip().startswith("*")` --, pero
    `concesion_beneficiario_no_enmascarado` rechaza un asterisco en
    CUALQUIER posición (`NOT LIKE '%*%'`, ampliado en la revisión I4 de
    `migraciones/0007_l1_concesiones.sql`). Antes de este arreglo, un
    asterisco no inicial en un nombre de organización --
    `"J44511038 ASOCIACION ESTRELLA * DEL MAR"`, el caso medido por la
    revisión del almacén -- producía una `Concesion` válida que la base
    rechazaba: el almacén tenía que interceptarla con un espejo del
    predicado del esquema, convirtiéndolo en la primera línea de defensa
    cuando debería ser la última. Decidirlo aquí deja la clasificación en
    un solo sitio.

    La asimetría es deliberada y no se toca: un asterisco en posición
    INICIAL sigue siendo el patrón de enmascarado de BDNS, y sigue
    ganando sobre cualquier otra clasificación -- `PersonaFisicaEnL1` en
    crudo, nunca cuarentena (Global Constraint 1: una fila de cuarentena
    también es persistencia)."""

    def test_asterisco_no_inicial_es_valor_fuera_de_rango(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "J44511038 ASOCIACION ESTRELLA * DEL MAR"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "beneficiario" in resultado.detalle

    def test_asterisco_al_final_tambien_es_valor_fuera_de_rango(self):
        # El predicado tiene que mirar CUALQUIER posición, no sólo "en
        # medio": un asterisco al final es tan no-inicial como uno en
        # medio, y la CHECK (`NOT LIKE '%*%'`) tampoco distingue.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "B12345678 SOCIEDAD RARA*"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "beneficiario" in resultado.detalle

    def test_asterisco_inicial_sigue_siendo_persona_fisica_no_cuarentena(self):
        # La asimetría deliberada, confirmada de nuevo aquí junto al caso
        # nuevo: un asterisco en la primera posición (tras strip()) sigue
        # lanzando, nunca cuarentena.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "***1234** NOMBRE ENMASCARADO"

        with pytest.raises(PersonaFisicaEnL1):
            parsear(registro, instrumentos=instrumentos)

    def test_si_lleva_las_dos_cosas_gana_la_persona_fisica(self):
        # Un beneficiario que empieza por '*' Y tiene otro '*' más
        # adelante: la restricción del propietario (persona física) gana
        # sobre cualquier otra clasificación -- nunca cuarentena, ni
        # siquiera cuando el registro también tiene el defecto del test
        # de arriba.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "***1234** NOMBRE * CON OTRO ASTERISCO"

        with pytest.raises(PersonaFisicaEnL1):
            parsear(registro, instrumentos=instrumentos)


class TestNif:
    def test_extrae_el_nif_del_prefijo_de_beneficiario(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "J44511038 AGROGANADERIA BELLES Y BELLES SCP"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nif_beneficiario == "J44511038"
        assert resultado.beneficiario_raw == "J44511038 AGROGANADERIA BELLES Y BELLES SCP"

    def test_beneficiario_sin_nif_al_principio_se_admite_con_none(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "ASOCIACION SIN NIF RECONOCIBLE EN CABEZA"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nif_beneficiario is None
        assert resultado.beneficiario_raw == "ASOCIACION SIN NIF RECONOCIBLE EN CABEZA"

    def test_nif_mal_digito_de_control_no_se_valida_y_se_acepta(self):
        # DNI con letra de control demostrablemente incorrecta: no se
        # rechaza por eso -- el brief prohíbe validar el dígito/letra de
        # control, porque sigue siendo la clave que publicó la fuente.
        #
        # Ronda de arreglo 1, M-1: este test usaba "12345678Z", y esa letra
        # es la CORRECTA (algoritmo oficial: posición `numero % 23` en la
        # cadena de 23 letras de abajo -- para 12345678 da Z), así que no
        # demostraba nada: un `_extraer_nif` que sí validase el dígito de
        # control habría aceptado ese valor igual. El cálculo va en el
        # propio test para que quede demostrado, no afirmado.
        letra_correcta = "TRWAGMYFPDXBNJZSQVHLCKE"[12345678 % 23]
        assert letra_correcta == "Z"
        letra_incorrecta = "A"
        assert letra_incorrecta != letra_correcta

        instrumentos = _instrumentos()
        registro = _plantilla()
        nif_mal_calculado = f"12345678{letra_incorrecta}"
        registro["beneficiario"] = f"{nif_mal_calculado} NOMBRE CUALQUIERA SL"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nif_beneficiario == nif_mal_calculado


class TestExtraccionDeNifParametrizada:
    """Revisión, Q-8 (Important): el comportamiento del NIF es correcto en
    las tres formas -- verificado por el revisor a mano en diez casos --
    pero los tres tests de `TestNif` sólo cubren un CIF de 9 caracteres y
    un DNI, así que nada lo comprueba de verdad. Tres mutaciones, las tres
    verdes: romper `_NIE` (falso negativo, parte una entidad), quitar
    `.upper()` de `_extraer_nif` (falso negativo sobre minúsculas), y
    quitar las anclas `^...$` de `_CIF` (falso positivo: un token más
    largo que 9 caracteres con forma de CIF se aceptaría entero, agrupando
    dos entidades distintas). El NIF es la clave de entidad de la unidad
    5 -- estos diez casos, parametrizados, son el test que faltaba."""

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
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = beneficiario

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nif_beneficiario == nif_esperado


class TestAyudaSuperaImporte:
    def test_ayuda_mayor_que_importe_se_marca_como_concesion_no_cuarentena(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = 100.0
        registro["ayudaEquivalente"] = 200.0

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.ayuda_supera_importe is True

    def test_ayuda_estrictamente_menor_no_se_marca(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = 200.0
        registro["ayudaEquivalente"] = 150.0

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.ayuda_supera_importe is False

    def test_ayuda_igual_al_importe_no_se_marca(self):
        # Revisión, Q-3 (Important): el borde real. Medido sobre el
        # fixture, importe == ayudaEquivalente en 600 de 600 registros --
        # la totalidad del día vive exactamente en este borde. El test
        # anterior (`importe=200, ayudaEquivalente=150`) es estrictamente
        # menor y nunca ejercita el "igual": verificado por mutación,
        # cambiar `>` por `>=` en el parser deja esa tanda en verde. Con
        # `>=`, las 291 filas de organización saldrían con
        # `ayuda_supera_importe = True` y las 291 violarían
        # `CONSTRAINT concesion_bandera_coherente` al insertar -- la
        # ingesta entera del día fallaría con la tanda del parser en
        # verde.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = 200.0
        registro["ayudaEquivalente"] = 200.0

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.ayuda_supera_importe is False


class TestImportesComoDecimal:
    def test_float_con_decimales_largos_via_str_no_via_binario(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = 0.1
        registro["ayudaEquivalente"] = 0.1

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.importe == Decimal("0.1")
        # El Decimal binario de 0.1 no es exacto -- si el parser pasara por
        # float en vez de str(), esta comparación fallaría.
        assert resultado.importe != Decimal(0.1)

    def test_importe_entero_tambien_es_exacto(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = 67731
        registro["ayudaEquivalente"] = 67731

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.importe == Decimal("67731")


class TestRutaMigracionConcesion:
    """Unidad 4, limpieza de integración: `_ruta_migracion_concesion` se
    redujo a un único candidato (la raíz de este repositorio) -- ver su
    docstring. Dos propiedades que hay que poder ver fallar para creer
    que se comprueban de verdad:

    - Encuentra la migración real cuando está donde tiene que estar (hoy,
      siempre: está fusionada en esta rama).
    - Devuelve `None` -- nunca lanza, nunca inventa una ruta -- cuando no
      está, simulado sin tocar `migraciones/0007_l1_concesiones.sql` (el
      runner de migraciones calcula el checksum del fichero entero:
      editarlo por una prueba lo rompería de verdad). La simulación fuerza
      la raíz que la función deriva de su propio `__file__`, apuntándola a
      un directorio temporal vacío -- ninguna de las tres tandas de
      atadura (`TestColumnasDeDominioCoincidenConLaMigracion`,
      `TestNulabilidadDeConcesionCoincideConLaMigracion`,
      `TestInvariantesCoincidenConLaMigracion`) se ve afectada, porque cada
      una llama a la función real dentro de su propio test."""

    def test_encuentra_la_migracion_en_la_raiz_de_este_repo(self):
        ruta = _ruta_migracion_concesion()

        assert ruta is not None
        assert ruta.name == "0007_l1_concesiones.sql"
        assert ruta.is_file()

    def test_devuelve_none_si_no_esta_en_la_raiz_de_este_repo(self, monkeypatch, tmp_path):
        # `tmp_path` no tiene ni `migraciones/` ni el fichero: apunta el
        # `__file__` del propio módulo de test ahí para que
        # `_ruta_migracion_concesion` derive una raíz vacía, sin rastrear
        # ningún otro sitio (ya no lo hace -- ésa es justo la propiedad de
        # esta ronda).
        modulo_test = sys.modules[__name__]
        monkeypatch.setattr(
            modulo_test,
            "__file__",
            str(tmp_path / "tests" / "parseo" / "test_concesiones.py"),
        )

        ruta = _ruta_migracion_concesion()

        assert ruta is None


class TestColumnasDeDominioCoincidenConLaMigracion:
    """Ronda de arreglo 1: el test que ata para siempre el conjunto de
    campos de `Concesion` al de columnas de dominio de la tabla `concesion`
    real (`migraciones/0007_l1_concesiones.sql`, tarea 1 -- la migración
    manda, no `01-model.md`, que está parcialmente desfasado). Si alguien
    añade una columna a la tabla o quita un campo a la tupla sin tocar el
    otro lado, este test se pone rojo -- sin necesidad de Postgres, leyendo
    el `CREATE TABLE` como texto."""

    def test_los_campos_de_concesion_son_exactamente_las_columnas_de_dominio(self):
        ruta = _ruta_migracion_concesion()
        if ruta is None:
            # Revisión, Q-4: un `pytest.skip` aquí degrada a "1 skipped"
            # con código de salida 0 -- verde -- justo en el momento de la
            # integración, que es cuando `Concesion` y `concesion` más
            # necesitan coincidir. Si la migración de L1 no aparece en
            # ningún sitio, la unidad 4 no está en un estado en el que
            # esta tanda deba pasar: `pytest.fail`, no `pytest.skip`.
            pytest.fail(
                "migraciones/0007_l1_concesiones.sql no se encontró en la "
                "raíz de este repositorio: sin la migración no se puede "
                "comprobar que Concesion siga coincidiendo con la tabla "
                "real; esto no es un 'skip', es un estado en el que esta "
                "atadura no se puede verificar"
            )
        columnas = _columnas_de_tabla(ruta.read_text(encoding="utf-8"), "concesion")
        columnas_de_dominio = columnas - _COLUMNAS_DE_LINAJE

        assert set(Concesion._fields) == columnas_de_dominio


class TestNulabilidadDeConcesionCoincideConLaMigracion:
    """Revisión, Q-5 (Important): `TestColumnasDeDominioCoincidenConLaMigracion`
    ata los NOMBRES; el docstring de `Concesion` promete que ata también
    **la nulabilidad** ("El conjunto y la nulabilidad de los campos siguen
    literalmente..."). Verificado por el revisor mutando la migración en
    memoria: volver `nivel2`/`url_br` a `NOT NULL`, o `importe` a `text`,
    dejaba esa atadura en verde -- exactamente lo que la ronda de arreglo 1
    cambió (`nivel2`/`url_br` de obligatorios a nulables, `id_persona` al
    revés) sin que ninguna guarda lo vigilase."""

    def test_la_opcionalidad_de_cada_campo_coincide_con_su_not_null(self):
        ruta = _ruta_migracion_concesion()
        if ruta is None:
            pytest.fail(
                "migraciones/0007_l1_concesiones.sql no se encontró en la "
                "raíz de este repositorio: sin la migración no se puede "
                "comprobar que la nulabilidad de Concesion siga "
                "coincidiendo con la tabla real"
            )
        columnas = _columnas_con_nulabilidad(ruta.read_text(encoding="utf-8"), "concesion")
        columnas_de_dominio = {
            campo: not_null
            for campo, not_null in columnas.items()
            if campo not in _COLUMNAS_DE_LINAJE
        }

        pistas_de_tipo = get_type_hints(Concesion)
        for campo, not_null in columnas_de_dominio.items():
            pista = pistas_de_tipo[campo]
            es_opcional = type(None) in get_args(pista)
            assert not_null == (not es_opcional), (
                f"{campo}: la migración dice NOT NULL={not_null} pero "
                f"Concesion.{campo} tiene el tipo {pista!r} "
                f"(¿opcional? {es_opcional}) -- no coinciden"
            )

    def test_el_parser_de_nulabilidad_detecta_not_null_sobre_sql_de_prueba(self):
        # Unidad de _columnas_con_nulabilidad en sí, sobre un CREATE TABLE
        # fabricado en memoria: el mismo experimento que el revisor hizo a
        # mano contra la migración real (nivel2 -> NOT NULL, importe ->
        # text), fijado aquí como test permanente en vez de una
        # verificación manual que no deja rastro.
        sql_de_prueba = """
        CREATE TABLE ejemplo (
          a text NOT NULL,
          b text,
          c integer NOT NULL, -- comentario que no cuenta como código
          d integer -- NOT NULL sólo en el comentario, no en el código
        );
        """
        columnas = _columnas_con_nulabilidad(sql_de_prueba, "ejemplo")
        assert columnas == {"a": True, "b": False, "c": True, "d": False}


class TestInvariantesCoincidenConLaMigracion:
    """Revisión, Q-2 (Important): `test_invariantes_son_las_cinco_documentadas`
    es una tautología (`X == X`) y el resto de la tanda sólo compara
    simbólicamente (`resultado.invariante == INVARIANTE_TIPO`), así que
    ningún test fijaba el valor de texto de ninguna de las constantes
    contra nada externo. Verificado por mutación del revisor: cambiar los
    literales a valores que el `CHECK` de `cuarentena` rechaza deja la
    tanda completa en verde.

    Este test ata los literales de verdad al `CHECK cuarentena_invariante_valido`
    de la migración, con la misma técnica de `_columnas_de_tabla`.

    **Igualdad, no subconjunto.** Cuando se escribió esta clase (ronda de
    arreglo 2) el `CHECK` de la migración ya admitía un quinto valor,
    `'valor_fuera_de_rango'`, que este módulo todavía no producía -- de
    ahí que la comprobación fuera entonces "subconjunto". La ronda 3
    resolvió esa discrepancia: `parsear` ahora clasifica un importe
    negativo/no finito y una cadena obligatoria vacía como
    `INVARIANTE_VALOR_FUERA_DE_RANGO` (ver `parsear` y las clases de test
    reclasificadas más abajo, con nota de la ronda 3 en cada una), así que
    `INVARIANTES` ya no es sólo un subconjunto: es **exactamente** el
    conjunto que la migración admite. La comprobación pasa a igualdad
    para que, si algún día alguien añade una sexta etiqueta a cualquiera
    de los dos lados sin tocar el otro, este test se entere."""

    def test_los_invariantes_son_exactamente_los_valores_del_check(self):
        ruta = _ruta_migracion_concesion()
        if ruta is None:
            pytest.fail(
                "migraciones/0007_l1_concesiones.sql no se encontró en la "
                "raíz de este repositorio: sin la migración no se puede "
                "comprobar que INVARIANTES siga coincidiendo con "
                "cuarentena.invariante"
            )
        permitidos = _valores_de_invariante_en_migracion(ruta.read_text(encoding="utf-8"))
        assert INVARIANTES == permitidos, (
            f"INVARIANTES y el CHECK cuarentena_invariante_valido de la "
            f"migración divergen -- sólo en INVARIANTES: "
            f"{INVARIANTES - permitidos}; sólo en la migración: "
            f"{permitidos - INVARIANTES}"
        )


class TestCamposNulables:
    """Ronda de arreglo 1: `nivel2` y `url_br` son nullable en la tabla
    real. Medido sobre el fixture: los 600 de 600 registros (incluidas las
    291 organizaciones) traen los dos campos rellenos -- así que la razón
    para admitirlos como `None` no es "la fuente los deja vacíos a
    menudo" (esa frase estaba en un comentario de
    `migraciones/0007_l1_concesiones.sql`, medido en `.worktrees/u4-esquema`
    @ `448ea22`, y es falsa contra este fixture; revisión, Q-12: si sigue
    así en esa rama es algo que este módulo no afirma ni depende de -- no
    se repite aquí una afirmación en presente sobre el estado de un
    fichero de otra tarea que no controlamos). La razón real: un solo día
    medido no demuestra que la fuente los rellene siempre, y declararlos
    obligatorios aquí mandaría a cuarentena un registro legítimo el día en
    que no vengan. Por eso los tests de estos dos campos fabrican el caso
    ausente a mano, en vez de buscarlo en el fixture (no lo tiene);
    `nivel3`, `descripcion_cooficial` y `codigo_invente` sí lo traen vacío
    de forma natural."""

    def test_nivel2_y_url_br_vienen_rellenos_en_los_600_del_fixture(self):
        # Fija la medición citada en el docstring de esta clase: no hay
        # ningún registro del día -- ni entre las 291 organizaciones -- que
        # traiga nivel2 o urlBR vacíos o ausentes.
        registros = _registros_del_dia()
        assert all(r.get("nivel2") not in (None, "") for r in registros)
        assert all(r.get("urlBR") not in (None, "") for r in registros)

    def test_nivel3_ausente_en_la_fuente_se_acepta_como_none(self):
        instrumentos = _instrumentos()
        orgs = _organizaciones()
        con_nivel3_nulo = [r for r in orgs if r.get("nivel3") in (None, "")]
        assert con_nivel3_nulo, "el fixture debería traer al menos un nivel3 nulo entre orgs"

        resultado = parsear(con_nivel3_nulo[0], instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nivel3 is None

    def test_nivel2_ausente_se_acepta_con_none_no_va_a_cuarentena(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["nivel2"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nivel2 is None

    def test_nivel2_vacio_tambien_se_acepta_con_none(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["nivel2"] = ""

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.nivel2 is None

    def test_url_br_ausente_se_acepta_con_none_no_va_a_cuarentena(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["urlBR"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.url_br is None

    def test_descripcion_cooficial_ausente_se_acepta_con_none(self):
        instrumentos = _instrumentos()
        orgs = _organizaciones()
        con_descripcion_nula = [r for r in orgs if r.get("descripcionCooficial") in (None, "")]
        assert con_descripcion_nula, "el fixture debería traer descripcionCooficial nula entre orgs"

        resultado = parsear(con_descripcion_nula[0], instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.descripcion_cooficial is None

    def test_codigo_invente_ausente_se_acepta_con_none(self):
        instrumentos = _instrumentos()
        orgs = _organizaciones()
        con_codigo_nulo = [r for r in orgs if r.get("codigoInvente") in (None, "")]
        assert con_codigo_nulo, "el fixture debería traer codigoInvente nulo entre orgs"

        resultado = parsear(con_codigo_nulo[0], instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.codigo_invente is None


class TestIdPersonaEsObligatorio:
    """Ronda de arreglo 1: `id_persona` es `bigint NOT NULL` en la tabla.
    Medido sobre los 600 registros del fixture: `idPersona` es `int` en
    los 600, sin ninguno ausente -- así que su ausencia se trata como
    `campo_obligatorio_ausente`, no como `None` admitido."""

    def test_idpersona_siempre_presente_y_entero_en_el_fixture(self):
        registros = _registros_del_dia()
        assert all(isinstance(r.get("idPersona"), int) for r in registros)

    def test_idpersona_ausente_va_a_cuarentena_como_campo_obligatorio(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["idPersona"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_CAMPO_AUSENTE
        assert "idPersona" in resultado.detalle

    def test_idpersona_presente_se_guarda_tal_cual(self):
        instrumentos = _instrumentos()
        registro = _plantilla()

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.id_persona == registro["idPersona"]


class TestNumeroConvocatoriaYConvocatoriaSonObligatorios:
    """Ronda de arreglo 1: `numero_convocatoria` y `convocatoria` son
    NOT NULL en la tabla y vienen siempre rellenos en el fixture (medido:
    0 vacíos/ausentes entre las 291 organizaciones)."""

    def test_numero_convocatoria_ausente_va_a_cuarentena(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["numeroConvocatoria"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_CAMPO_AUSENTE
        assert "numeroConvocatoria" in resultado.detalle

    def test_convocatoria_ausente_va_a_cuarentena(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["convocatoria"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_CAMPO_AUSENTE
        assert "convocatoria" in resultado.detalle

    def test_ambos_presentes_se_guardan_tal_cual(self):
        instrumentos = _instrumentos()
        registro = _plantilla()

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion)
        assert resultado.numero_convocatoria == registro["numeroConvocatoria"]
        assert resultado.convocatoria == registro["convocatoria"]


class TestCuarentenaPorInvariante:
    """Un registro por cada invariante de cuarentena (test 7 del brief):
    se comprueba el valor de `invariante` y que `detalle` nombra el
    campo.

    Ronda 3: dos de estos tests **cambiaron de etiqueta esperada** --
    `test_campo_obligatorio_vacio_cuenta_como_ausente` (renombrado
    `test_campo_de_texto_obligatorio_vacio_es_valor_fuera_de_rango`) y
    `test_importe_negativo_es_tipo_invalido` (renombrado
    `test_importe_negativo_es_valor_fuera_de_rango`) -- por el criterio
    nuevo del coordinador: `campo_obligatorio_ausente` es sólo ausencia
    (`None`/clave inexistente); una cadena presente pero vacía, o un
    importe presente con el tipo correcto pero un valor que la tabla
    rechaza, son `valor_fuera_de_rango`. Se avisa aquí en vez de dejar que
    el cambio de etiqueta pase desapercibido."""

    def test_campo_obligatorio_ausente(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["codConcesion"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_CAMPO_AUSENTE
        assert "codConcesion" in resultado.detalle

    def test_campo_de_texto_obligatorio_vacio_es_valor_fuera_de_rango(self):
        # Ronda 3: antes de esta ronda, `nivel1 = ""` clasificaba como
        # INVARIANTE_CAMPO_AUSENTE (mismo test, nombre viejo
        # `test_campo_obligatorio_vacio_cuenta_como_ausente`). El campo
        # SÍ está y es `str` -- el tipo es correcto -- así que ahora es
        # INVARIANTE_VALOR_FUERA_DE_RANGO (nivel1 tiene su propio
        # `CHECK ... <> ''` en la migración, extensión "revisión, I1").
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["nivel1"] = ""

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "nivel1" in resultado.detalle

    def test_importe_no_numerico_es_tipo_invalido(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = "no es un número"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO
        assert "importe" in resultado.detalle

    def test_importe_negativo_es_valor_fuera_de_rango(self):
        # Ronda 3: antes de esta ronda, esto clasificaba como
        # INVARIANTE_TIPO (mismo test, nombre viejo
        # `test_importe_negativo_es_tipo_invalido`). -5.0 es un `float`
        # perfectamente convertible a `Decimal` -- el tipo nunca fue el
        # problema, es que la tabla rechaza los importes negativos
        # (`CONSTRAINT concesion_importes_no_negativos`).
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = -5.0

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "importe" in resultado.detalle

    def test_tiene_proyecto_no_booleano_es_tipo_invalido(self):
        # bool("false") es True: por eso el parser no puede usar bool(valor).
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["tieneProyecto"] = "false"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO
        assert "tieneProyecto" in resultado.detalle

    def test_fecha_invalida(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["fechaConcesion"] = "03-09-2026"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_FECHA
        assert "fechaConcesion" in resultado.detalle

    def test_instrumento_desconocido(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = "UN INSTRUMENTO QUE NO EXISTE EN LA TAXONOMÍA"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_INSTRUMENTO
        assert "instrumento" in resultado.detalle


AUSENTE = object()


class TestElPrimerDefectoGana:
    """El docstring de `parsear` promete que las comprobaciones corren "en el
    orden en que aparece abajo, y el primer problema encontrado es el que se
    devuelve". Hasta aquí sólo la persona física tenía ese orden sostenido
    (`TestPersonaFisica`, Q-6); cada otro peldaño se probaba solo, con un
    registro que sólo disparaba a él. Un registro con **dos** defectos en
    peldaños consecutivos es lo único que dice cuál corre antes, y es
    exactamente lo que un reparto de la escalera en funciones puede
    reordenar sin que nada se ponga rojo.

    Un caso por cada pareja de peldaños consecutivos, de arriba abajo.
    **Mutación obligatoria**: intercambiar dos peldaños -> su caso en rojo."""

    @pytest.mark.parametrize(
        ("defectos", "invariante", "detalle"),
        [
            pytest.param(
                {"beneficiario": "   ", "codConcesion": AUSENTE},
                INVARIANTE_VALOR_FUERA_DE_RANGO, "beneficiario",
                id="beneficiario antes que los obligatorios",
            ),
            pytest.param(
                {"codConcesion": AUSENTE, "id": "x"},
                INVARIANTE_CAMPO_AUSENTE, "codConcesion",
                id="obligatorios antes que los enteros",
            ),
            pytest.param(
                {"id": "x", "nivel1": 5},
                INVARIANTE_TIPO, "id",
                id="enteros antes que los textos obligatorios",
            ),
            pytest.param(
                {"nivel1": 5, "nivel2": 5},
                INVARIANTE_TIPO, "nivel1",
                id="textos obligatorios antes que los nulables",
            ),
            pytest.param(
                {"nivel2": 5, "importe": "hola"},
                INVARIANTE_TIPO, "nivel2",
                id="textos nulables antes que importe",
            ),
            pytest.param(
                {"importe": "hola", "ayudaEquivalente": "hola"},
                INVARIANTE_TIPO, "importe",
                id="importe antes que ayudaEquivalente",
            ),
            pytest.param(
                {"ayudaEquivalente": "hola", "tieneProyecto": "false"},
                INVARIANTE_TIPO, "ayudaEquivalente",
                id="ayudaEquivalente antes que tieneProyecto",
            ),
            pytest.param(
                {"tieneProyecto": "false", "fechaConcesion": "x"},
                INVARIANTE_TIPO, "tieneProyecto",
                id="tieneProyecto antes que fechaConcesion",
            ),
            pytest.param(
                {"fechaConcesion": "x", "fechaAlta": "x"},
                INVARIANTE_FECHA, "fechaConcesion",
                id="fechaConcesion antes que fechaAlta",
            ),
            pytest.param(
                {"fechaAlta": "x", "instrumento": "NO EXISTE"},
                INVARIANTE_FECHA, "fechaAlta",
                id="fechaAlta antes que instrumento",
            ),
            pytest.param(
                {"instrumento": "NO EXISTE", "finalidad": 10**5000},
                INVARIANTE_INSTRUMENTO, "instrumento=",
                id="instrumento antes que el espejo de serialización",
            ),
            pytest.param(
                {"finalidad": 10**5000, "anidado": [10**5000]},
                INVARIANTE_VALOR_FUERA_DE_RANGO, "finalidad",
                id="el espejo nombra el campo antes de que el fondo de red diga 'registro'",
            ),
        ],
    )
    def test_el_primer_peldano_que_falla_es_el_que_se_devuelve(
        self, defectos, invariante, detalle
    ):
        registro = _plantilla()
        for campo, valor in defectos.items():
            if valor is AUSENTE:
                del registro[campo]
            else:
                registro[campo] = valor

        resultado = parsear(registro, instrumentos=_instrumentos())

        assert isinstance(resultado, RegistroEnCuarentena)
        # `startswith` y no un `split("=")` en los dos lados: partiendo
        # también el esperado, el caso del instrumento comparaba
        # `"instrumento"` contra `"instrumento"` y no miraba nunca el texto
        # que viene detrás del `=`. Así dice lo mismo en once casos y algo
        # más en el duodécimo.
        assert resultado.invariante == invariante
        assert resultado.detalle.startswith(detalle)


class TestClasificacionDeInvarianteRonda3:
    """Ronda 3: casos nuevos que el criterio del coordinador distingue por
    primera vez -- antes de esta ronda, todos caían en
    `INVARIANTE_CAMPO_AUSENTE` (una mentira para los que sí tienen valor,
    sólo que uno inválido) o, para `id`/`idConvocatoria`/`idPersona`, no
    se comprobaban en absoluto (un valor no entero se habría colado sin
    convertir en un campo tipado como `int`)."""

    def test_beneficiario_ausente_es_campo_obligatorio_ausente(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        del registro["beneficiario"]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_CAMPO_AUSENTE
        assert "beneficiario" in resultado.detalle

    def test_beneficiario_de_tipo_incorrecto_es_tipo_invalido(self):
        # Antes de la ronda 3, un beneficiario no-string (presente) caía
        # en INVARIANTE_CAMPO_AUSENTE junto con el ausente de verdad y el
        # vacío -- los tres casos distintos, una sola etiqueta.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = 12345

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO
        assert "beneficiario" in resultado.detalle

    @pytest.mark.parametrize("valor", ["", "   "])
    def test_beneficiario_vacio_o_solo_espacios_es_valor_fuera_de_rango(self, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "beneficiario" in resultado.detalle

    @pytest.mark.parametrize("valor", ["", "   "])
    def test_instrumento_vacio_o_solo_espacios_es_valor_fuera_de_rango_no_instrumento_desconocido(
        self, valor
    ):
        # Distinto de test_instrumento_desconocido: una cadena vacía (o que
        # sólo trae espacios) tiene el tipo correcto (str) pero viola el
        # CHECK ... <> '' de instrumento_raw; un texto de verdad que no
        # empareja con la taxonomía es un fallo distinto
        # (INVARIANTE_INSTRUMENTO).
        #
        # Unidad 4, limpieza de integración: hasta este arreglo,
        # `instrumento = "   "` normalizaba a la cadena vacía
        # (`_normalizar_instrumento` colapsa espacios) y no emparejaba con
        # ninguna clave de la taxonomía, así que salía como
        # INVARIANTE_INSTRUMENTO -- una etiqueta que afirma "lo busqué en
        # la taxonomía y no está", cuando lo que pasó es que el campo
        # estaba en blanco. Decisión del coordinador: un valor en blanco
        # tras `strip()` es `valor_fuera_de_rango`, igual que ya lo era
        # `beneficiario = "   "` (ver el test de arriba). El de `""` ya
        # pasaba antes de este arreglo; se deja parametrizado junto al de
        # `"   "` para que las dos formas de "vacío" se comprueben juntas.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "instrumento" in resultado.detalle

    @pytest.mark.parametrize("campo", ["codConcesion", "numeroConvocatoria", "convocatoria", "nivel1"])
    @pytest.mark.parametrize("valor", ["", "   "])
    def test_texto_obligatorio_vacio_o_solo_espacios_es_valor_fuera_de_rango(self, campo, valor):
        # Unidad 4, limpieza de integración: la misma asimetría que
        # `instrumento`, medida en los otros cuatro campos de
        # `_CAMPOS_TEXTO_OBLIGATORIOS`. Antes de este arreglo, sólo se
        # comprobaba `valor == ""`: un valor de puros espacios (`"   "`)
        # no era `""`, así que pasaba el chequeo sin más y el registro se
        # admitía con ese campo relleno de espacios -- ni cuarentena ni
        # aviso, cuando la migración exige `CHECK ... <> ''` sobre la
        # columna y "sólo espacios" es, en la práctica, la misma cosa que
        # una cadena vacía. Ahora un valor en blanco tras `strip()` cuenta
        # como vacío de forma uniforme en todo campo de texto obligatorio.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert campo in resultado.detalle

    @pytest.mark.parametrize("campo", ["codConcesion", "numeroConvocatoria", "convocatoria", "nivel1"])
    def test_texto_obligatorio_con_espacios_alrededor_de_contenido_real_se_admite_verbatim(
        self, campo
    ):
        # El `strip()` de arriba es para **decidir** si el campo cuenta
        # como vacío, no para transformar lo que se persiste: un valor con
        # contenido real y espacios alrededor no es cuarentena, y lo que
        # se guarda es el valor exacto que publicó la fuente, espacios
        # incluidos -- la misma regla que ya protege `beneficiario_raw`
        # (`AGENTS.md`: "Store what the source said... incluyendo el
        # espacio final en 'ES - ESPAÑA '").
        instrumentos = _instrumentos()
        registro = _plantilla()
        valor_con_espacios = "  CONTENIDO REAL CON ESPACIOS  "
        registro[campo] = valor_con_espacios

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, Concesion), (
            f"{campo}={valor_con_espacios!r} tiene contenido real (no está "
            f"en blanco tras strip()) y fue rechazado: {resultado!r}"
        )
        columna = _TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA[campo]
        assert getattr(resultado, columna) == valor_con_espacios, (
            f"{columna} no conserva los espacios de alrededor tal y como "
            f"llegaron: el strip() de la decisión de cuarentena no debe "
            f"tocar lo que se persiste"
        )

    @pytest.mark.parametrize("campo", ["id", "idConvocatoria", "idPersona"])
    def test_id_vacio_es_tipo_invalido(self, campo):
        # Antes de la ronda 3, "" contaba como "ausente" (INVARIANTE_CAMPO_AUSENTE)
        # para estos tres campos; ahora "ausente" es sólo None/clave
        # inexistente, así que una cadena vacía presente en un campo
        # bigint es un problema de tipo, no de ausencia.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = ""

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO
        assert campo in resultado.detalle

    @pytest.mark.parametrize("campo", ["id", "idConvocatoria", "idPersona"])
    def test_id_no_entero_es_tipo_invalido(self, campo):
        # Antes de la ronda 3, un valor no entero (que no fuera "" ni
        # None) para estos campos no se comprobaba en absoluto: se habría
        # colado sin convertir en un Concesion tipado como int. Cierra esa
        # laguna a la vez que aplica el criterio nuevo.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = "no es un entero"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO
        assert campo in resultado.detalle


#: Los nueve campos de texto de `Concesion` que vienen de la fuente, con el
#: nombre crudo y el de la columna. Cuatro son `text NOT NULL` y cinco
#: `text` nullable; los nueve estaban sin chequeo de tipo hasta la ronda 4
#: (re-revisión, N-3). `beneficiario` e `instrumento` no están aquí, pero
#: no por falta de chequeo: los dos tienen el suyo propio, en el sitio de
#: `parsear` donde tiene que correr -- `beneficiario` el primero de todo
#: (de él depende la detección de persona física, ronda 3) e `instrumento`
#: junto al emparejamiento con la taxonomía (ronda 5). Ver
#: `test_ninguna_columna_de_texto_se_escapa_del_chequeo_de_tipo`, que no
#: deja que ninguna de las once se quede fuera sin motivo escrito.
_TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA = {
    "codConcesion": "cod_concesion",
    "numeroConvocatoria": "numero_convocatoria",
    "convocatoria": "convocatoria",
    "nivel1": "nivel1",
}
_TEXTO_NULABLE_CRUDO_A_COLUMNA = {
    "descripcionCooficial": "descripcion_cooficial",
    "nivel2": "nivel2",
    "nivel3": "nivel3",
    "codigoInvente": "codigo_invente",
    "urlBR": "url_br",
}

#: Valores que no son texto y que la fuente podría mandar por un JSON mal
#: formado o por un cambio de contrato: los dos escalares (`int`, `float`)
#: y los dos contenedores (`list`, `dict`) que la re-revisión metió de
#: verdad en una `Concesion`.
_NO_TEXTO = [12345, 3.14, ["una", "lista"], {"a": 1}]


class TestCamposDeTextoConTipoInvalidoRonda4:
    """Re-revisión, N-3 (**Important**): la ronda 3 cerró el lado `int`
    (`_CAMPOS_ENTEROS_OBLIGATORIOS`) porque un valor no entero entraba sin
    convertir en un campo tipado `int`. La otra mitad del mismo bug seguía
    abierta: no había **ningún** `isinstance(..., str)` en el módulo
    aparte del de `beneficiario`, así que un `int`, un `float`, una
    `list` o un `dict` entraban sin convertir en los nueve campos de
    texto que vienen de la fuente.

    Medido por el re-revisor antes de esta ronda, en una sola fila que
    salía como `Concesion` **válida**: `cod_concesion=12345`,
    `convocatoria=['una','lista']`, `nivel1=7`, `nivel2={'a':1}`,
    `url_br=3.14`. Reproducido aquí en
    `test_la_fila_de_la_re_revision_ya_no_sale_como_concesion`.

    Criterio aplicado (el del módulo, que esta ronda no toca): el valor no
    es del tipo que toca y no se puede convertir -> `INVARIANTE_TIPO`. **No
    se convierte con `str()` por amabilidad**: la fuente mandó otra cosa, y
    hacerla pasar por texto es justo lo que la cuarentena existe para
    impedir."""

    @pytest.mark.parametrize("campo", sorted(_TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA))
    @pytest.mark.parametrize("valor", _NO_TEXTO)
    def test_campo_de_texto_obligatorio_no_str_es_tipo_invalido(self, campo, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena), (
            f"{campo}={valor!r} (un {type(valor).__name__}) salió como "
            f"Concesion: un no-texto acaba de entrar sin convertir en una "
            f"columna text"
        )
        assert resultado.invariante == INVARIANTE_TIPO
        assert campo in resultado.detalle

    @pytest.mark.parametrize("campo", sorted(_TEXTO_NULABLE_CRUDO_A_COLUMNA))
    @pytest.mark.parametrize("valor", _NO_TEXTO)
    def test_campo_de_texto_nulable_no_str_es_tipo_invalido(self, campo, valor):
        # Nullable no quiere decir "de cualquier tipo": la columna sigue
        # siendo `text`. Lo único que la nulabilidad permite es `None` (o
        # la clave ausente), que `TestCamposNulables` ya fija como
        # admitido, y que estos casos no tocan.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena), (
            f"{campo}={valor!r} (un {type(valor).__name__}) salió como "
            f"Concesion: un no-texto acaba de entrar sin convertir en una "
            f"columna text nullable"
        )
        assert resultado.invariante == INVARIANTE_TIPO
        assert campo in resultado.detalle

    def test_la_fila_de_la_re_revision_ya_no_sale_como_concesion(self):
        # La fila exacta que el re-revisor consiguió admitir: cinco campos
        # de texto con cinco tipos que no son texto, en un solo registro.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro.update(
            {
                "codConcesion": 12345,
                "convocatoria": ["una", "lista"],
                "nivel1": 7,
                "nivel2": {"a": 1},
                "urlBR": 3.14,
            }
        )

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena), (
            f"la fila de la re-revisión sigue saliendo admitida: {resultado!r}"
        )
        assert resultado.invariante == INVARIANTE_TIPO

    @pytest.mark.parametrize(
        "campo",
        sorted(_TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA) + sorted(_TEXTO_NULABLE_CRUDO_A_COLUMNA),
    )
    def test_ningun_campo_de_texto_admitido_contradice_su_anotacion(self, campo):
        # La otra cara del mismo contrato, comprobada sobre el objeto que
        # sale y no sobre la etiqueta de cuarentena: si `parsear` devuelve
        # una `Concesion`, el valor de cada campo anotado `str`/`str | None`
        # es de verdad un `str` o `None`. Mide la corrupción directamente
        # -- es la aserción que habría cazado N-3 aunque la etiqueta
        # elegida hubiera sido otra.
        instrumentos = _instrumentos()
        columna = {**_TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA, **_TEXTO_NULABLE_CRUDO_A_COLUMNA}[campo]
        for valor in _NO_TEXTO:
            registro = _plantilla()
            registro[campo] = valor
            resultado = parsear(registro, instrumentos=instrumentos)
            if isinstance(resultado, Concesion):
                obtenido = getattr(resultado, columna)
                assert isinstance(obtenido, str) or obtenido is None, (
                    f"Concesion.{columna} está anotado str (o str | None) y "
                    f"salió con un {type(obtenido).__name__}: {obtenido!r}"
                )

    def test_ninguna_columna_de_texto_se_escapa_del_chequeo_de_tipo(self):
        # N-3 existió porque una lista de campos se quedó corta y nada lo
        # notó. Esta es la guarda contra esa deriva: cada campo de
        # `Concesion` anotado `str`/`str | None` tiene que estar en una de
        # las dos listas de chequeo de tipo, o en la lista de excepciones
        # de abajo -- que lleva el motivo escrito al lado, uno por uno. Si
        # la migración añade una columna `text` y nadie la mete en su
        # lista, este test se pone rojo nombrándola.
        from boe_agent.parseo.concesiones import (
            _CAMPOS_TEXTO_NULABLES,
            _CAMPOS_TEXTO_OBLIGATORIOS,
        )

        #: Columnas de texto que vienen de la fuente y tienen su chequeo
        #: `isinstance(..., str)` propio, fuera de las dos listas porque
        #: cada una necesita correr en un sitio concreto de `parsear`.
        #: **Cubiertas, no exentas**: al lado va el test que lo fija.
        con_chequeo_propio = {
            # Lo primero de todo, porque de él depende la detección de
            # persona física (ronda 3).
            # -> TestClasificacionDeInvarianteRonda3::
            #    test_beneficiario_de_tipo_incorrecto_es_tipo_invalido
            "beneficiario_raw": "beneficiario",
            # Junto al emparejamiento con la taxonomía (ronda 5).
            # -> TestInstrumentoNoTextoRonda5::
            #    test_instrumento_no_str_es_tipo_invalido_no_instrumento_desconocido
            "instrumento_raw": "instrumento",
        }
        #: Columnas de texto que NO vienen de la fuente: nada que
        #: comprobar, porque las produce este módulo. Es la única lista de
        #: exentas que queda -- la ronda 5 sacó `instrumento_raw` de aquí
        #: al darle chequeo propio.
        excepciones = {
            # `_extraer_nif` devuelve el `str` en mayúsculas o `None`.
            "nif_beneficiario": "derivada",
            # `canonico.hash_canonico` devuelve un `str` hexadecimal.
            "content_hash": "derivada",
            "fila_hash": "derivada",
        }
        cubiertas = (
            {_TEXTO_OBLIGATORIO_CRUDO_A_COLUMNA[c] for c in _CAMPOS_TEXTO_OBLIGATORIOS}
            | {_TEXTO_NULABLE_CRUDO_A_COLUMNA[c] for c in _CAMPOS_TEXTO_NULABLES}
            | set(con_chequeo_propio)
        )

        anotaciones = get_type_hints(Concesion)
        de_texto = {
            campo
            for campo, anotacion in anotaciones.items()
            if anotacion is str or (str in get_args(anotacion) and type(None) in get_args(anotacion))
        }

        sin_cubrir = de_texto - cubiertas - set(excepciones)
        assert sin_cubrir == set(), (
            f"columnas de texto de Concesion sin chequeo de tipo y sin "
            f"excepción declarada: {sorted(sin_cubrir)} -- es exactamente "
            f"la deriva que produjo N-3"
        )
        # Y en la otra dirección: una excepción que ya no corresponde a
        # ninguna columna de texto es ruido que hay que quitar.
        assert set(excepciones) <= de_texto, (
            f"excepciones declaradas que ya no son columnas de texto de "
            f"Concesion: {sorted(set(excepciones) - de_texto)}"
        )


class TestInstrumentoNoTextoRonda5:
    """Ronda 5, decisión del coordinador: un `instrumento` que no es texto
    es `tipo_invalido`, **no** `instrumento_desconocido`.

    Hasta la ronda 4 esto se dejó como estaba, porque nada corrupto se
    almacenaba (`str()` convertía antes de guardar) y el registro iba a
    cuarentena igual. El motivo por el que cambia no es la corrupción: es
    la **honestidad de la etiqueta**. `instrumento_desconocido` afirma
    algo concreto y comprobable -- *lo busqué en la taxonomía y no está*
    -- y manda a quien revise la cuarentena a mirar la taxonomía. Si lo
    que llegó es un entero, la taxonomía no tiene ningún problema y ese
    rato se pierde en el sitio equivocado. `tipo_invalido` dice lo que
    pasó de verdad.

    Es el mismo criterio que ya rige en el módulo y que la ronda 4 aplicó
    a las otras nueve columnas de texto, sólo que aquí la etiqueta vieja
    no era una mentira sobre el tipo sino sobre **dónde está el
    problema**."""

    @pytest.mark.parametrize("valor", _NO_TEXTO)
    def test_instrumento_no_str_es_tipo_invalido_no_instrumento_desconocido(self, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_TIPO, (
            f"instrumento={valor!r} (un {type(valor).__name__}) se archivó "
            f"como {resultado.invariante!r}: esa etiqueta manda a revisar la "
            f"taxonomía, que no tiene nada que ver con este fallo"
        )
        assert "instrumento" in resultado.detalle

    def test_el_texto_que_no_empareja_sigue_siendo_instrumento_desconocido(self):
        # El contrapunto, para que el cambio de arriba no se lleve por
        # delante la etiqueta que sí es cierta: un `str` no vacío que la
        # taxonomía no conoce sigue siendo instrumento_desconocido. Si un
        # día alguien "simplifica" mandando todo a tipo_invalido, este
        # test lo caza.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = "UN INSTRUMENTO QUE NO EXISTE EN LA TAXONOMÍA"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_INSTRUMENTO
        assert "UN INSTRUMENTO QUE NO EXISTE" in resultado.detalle


class TestInstrumentoDesconocidoDetalleSaneado:
    """Ronda de revisión: el `detalle` de `instrumento_desconocido`
    incrustaba el texto crudo del instrumento sin sanear
    (`f"instrumento={instrumento_raw!r}"`). Si ese texto trae un
    asterisco, `cuarentena_detalle_no_enmascarado`
    (`CHECK (detalle NOT LIKE '%*%')`, migración) rechaza la fila de
    cuarentena misma -- el almacén tenía que redactar el mensaje entero al
    escribir (`_sanear_para_cuarentena`), perdiendo el diagnóstico
    legible por completo.

    Se sanea aquí, sustituyendo el asterisco por `#` en vez de redactar
    todo el mensaje: a diferencia de `beneficiario`, este texto
    (`instrumento`, libre de la taxonomía) nunca decide si hay una
    persona física, así que no hay ningún nombre real que arriesgarse a
    dejar a medio limpiar -- sustituir conserva el diagnóstico legible
    sin ese riesgo."""

    def test_instrumento_con_asterisco_no_deja_ningun_asterisco_en_el_detalle(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["instrumento"] = "INSTRUMENTO * RARO QUE NO EXISTE"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_INSTRUMENTO
        assert "*" not in resultado.detalle
        # Saneado, no borrado: el resto del diagnóstico sigue legible.
        assert "INSTRUMENTO" in resultado.detalle
        assert "RARO QUE NO EXISTE" in resultado.detalle


class TestHashes:
    def test_parsear_el_mismo_registro_dos_veces_da_los_mismos_hashes(self):
        instrumentos = _instrumentos()
        registro = _plantilla()

        r1 = parsear(copy.deepcopy(registro), instrumentos=instrumentos)
        r2 = parsear(copy.deepcopy(registro), instrumentos=instrumentos)

        assert isinstance(r1, Concesion) and isinstance(r2, Concesion)
        assert r1.content_hash == r2.content_hash
        assert r1.fila_hash == r2.fila_hash

    def test_dos_registros_que_difieren_en_un_campo_dan_fila_hash_distinto(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        otro = copy.deepcopy(registro)
        otro["nivel1"] = registro["nivel1"] + " (variante de test)"

        r1 = parsear(registro, instrumentos=instrumentos)
        r2 = parsear(otro, instrumentos=instrumentos)

        assert isinstance(r1, Concesion) and isinstance(r2, Concesion)
        assert r1.fila_hash != r2.fila_hash
        assert r1.content_hash != r2.content_hash


def _registro_base_determinista() -> dict:
    """Una copia de un registro real de organización con todos los campos
    que `TestFilaHashDependeDeCadaCampoNormalizado` va a mutar fijados a un
    valor conocido de antemano -- para que cada mutación de la tabla
    garantice un cambio real, sin depender de qué haya heredado
    incidentalmente `_organizaciones()[0]`."""
    registro = _plantilla()
    registro.update(
        {
            "importe": 1000.0,
            "ayudaEquivalente": 500.0,
            "tieneProyecto": False,
            "instrumento": "SUBVENCIÓN y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN ",
            "beneficiario": "J44511038 RAZON SOCIAL BASE SL",
            "fechaConcesion": "2026-01-01",
            "fechaAlta": "2026-01-02",
            "codConcesion": "SB-BASE-0001",
            "idConvocatoria": 111111,
            "numeroConvocatoria": "BASE-0001",
            "convocatoria": "CONVOCATORIA BASE",
            "descripcionCooficial": "DESCRIPCION BASE",
            "nivel1": "NIVEL1 BASE",
            "nivel2": "NIVEL2 BASE",
            "nivel3": "NIVEL3 BASE",
            "codigoInvente": "COD-BASE",
            "urlBR": "https://ejemplo.base/x",
            "idPersona": 42,
            "id": 1,
        }
    )
    return registro


class TestFilaHashEsIndependienteDeContentHash:
    """Revisión, Q-1 (**Critical**): `fila_hash` existe *sólo* para
    detectar que el parser produce algo distinto sobre el mismo crudo --
    the load-bearing design decision del brief. Verificado por el
    revisor: `fila_hash = content_hash` deja la tanda completa en `335
    passed`, porque el único test anterior (`nivel1` distinto) mueve los
    dos hashes a la vez y no distingue una función de la otra. Estos dos
    tests exigen que se muevan por separado, en las dos direcciones."""

    def test_mismo_crudo_con_instrumentos_distintos_mueve_solo_fila_hash(self):
        # Simula "se arregló el parser" sin tocar el crudo en absoluto: la
        # misma tabla de instrumentos, pero con los ids desplazados, hace
        # que la misma descripción empareje con un id distinto. El
        # registro no cambia ni un byte -> content_hash tiene que ser
        # idéntico; el valor normalizado (`instrumento`) sí cambia -> eso
        # es justo lo que fila_hash existe para detectar.
        registro = _registro_base_determinista()
        tabla = _cargar("instrumentos")
        indice_real = indice_de_instrumentos([(t["id"], t["descripcion"]) for t in tabla])
        indice_desplazado = indice_de_instrumentos(
            [(t["id"] + 1000, t["descripcion"]) for t in tabla]
        )

        r1 = parsear(copy.deepcopy(registro), instrumentos=indice_real)
        r2 = parsear(copy.deepcopy(registro), instrumentos=indice_desplazado)

        assert isinstance(r1, Concesion) and isinstance(r2, Concesion)
        assert r1.instrumento != r2.instrumento
        assert r1.content_hash == r2.content_hash, "el crudo es idéntico: content_hash no puede moverse"
        assert r1.fila_hash != r2.fila_hash, "el valor normalizado cambió: fila_hash tiene que moverse"

    def test_una_extraccion_de_nif_distinta_sobre_el_mismo_crudo_mueve_fila_hash(self, monkeypatch):
        # Simetría con el test del instrumento, para `nif_beneficiario`:
        # simula que una versión futura mejora `_extraer_nif` (reconoce
        # una forma que hoy no reconoce, por ejemplo) sin que el registro
        # cambie ni un byte. `nif_beneficiario` es una extracción nuestra,
        # no la fuente -- exactamente el tipo de "arreglo del parser sin
        # mover el crudo" que fila_hash existe para detectar.
        import boe_agent.parseo.concesiones as modulo_concesiones

        registro = _registro_base_determinista()
        instrumentos = _instrumentos()

        r1 = parsear(copy.deepcopy(registro), instrumentos=instrumentos)
        monkeypatch.setattr(modulo_concesiones, "_extraer_nif", lambda beneficiario: "X0000000X")
        r2 = parsear(copy.deepcopy(registro), instrumentos=instrumentos)

        assert isinstance(r1, Concesion) and isinstance(r2, Concesion)
        assert r1.nif_beneficiario != r2.nif_beneficiario
        assert r1.content_hash == r2.content_hash, "el crudo es idéntico: content_hash no puede moverse"
        assert r1.fila_hash != r2.fila_hash, "el nif extraído cambió: fila_hash tiene que moverse"

    def test_normalizacion_borra_la_diferencia_mueve_solo_content_hash(self):
        # El caso simétrico: dos crudos DISTINTOS (uno trae nivel2 como
        # cadena vacía, el otro no trae la clave en absoluto) que
        # `_o_none` normaliza al mismo valor (`None`). El JSON que hashea
        # content_hash difiere de verdad -> content_hash tiene que
        # diferir; el valor normalizado es idéntico -> fila_hash tiene que
        # coincidir.
        instrumentos = _instrumentos()
        con_clave_vacia = _registro_base_determinista()
        con_clave_vacia["nivel2"] = ""
        sin_clave = copy.deepcopy(con_clave_vacia)
        del sin_clave["nivel2"]

        r1 = parsear(con_clave_vacia, instrumentos=instrumentos)
        r2 = parsear(sin_clave, instrumentos=instrumentos)

        assert isinstance(r1, Concesion) and isinstance(r2, Concesion)
        assert r1.nivel2 is None and r2.nivel2 is None
        assert r1.content_hash != r2.content_hash, "el crudo sí difiere: content_hash tiene que diferir"
        assert r1.fila_hash == r2.fila_hash, "el valor normalizado es idéntico: fila_hash no puede diferir"


class TestFilaHashDependeDeCadaCampoNormalizado:
    """Revisión, Q-1: segunda mutación del revisor -- calcular `fila_hash`
    sobre un subconjunto que omite `importe`, `ayuda_equivalente`,
    `nif_beneficiario`, `instrumento`, `ayuda_supera_importe`,
    `fecha_concesion` y `tiene_proyecto` -- deja la tanda en verde si nada
    comprueba esos campos uno a uno (y el resto de campos de `Concesion`
    tampoco estaban cubiertos). Un mutante por campo, sobre la misma base
    determinista: cambiar sólo ese campo en el crudo tiene que mover
    `fila_hash`.

    **Re-revisión, N-1 (ronda 4).** El docstring prometía "un mutante por
    campo" y no lo cumplía: barridos los 22 campos uno a uno, tres
    omisiones dejaban la tanda **verde** -- `ayuda_equivalente`,
    `ayuda_supera_importe` e `instrumento_raw` -- por enmascaramiento
    mutuo dentro de un mismo caso. El mutante `("ayudaEquivalente", 2000.0)`
    volteaba también la bandera (base: `importe=1000,0`, `ayuda=500,0`),
    así que el rojo llegaba por la bandera y no por la columna; y el
    mutante `("instrumento", "GARANTÍA")` movía el id y el texto crudo a la
    vez. Dos cambios aquí, los dos medidos antes de escribirlos:

    - `ayudaEquivalente` pasa de `2000.0` a **`800.0`**: sigue moviendo
      `fila_hash` y **no** voltea `ayuda_supera_importe` (medido:
      `800,0 > 1000,0` es `False`, igual que la base), así que el rojo de
      este caso ya sólo puede venir de `ayuda_equivalente`.
    - un caso nuevo para `instrumento` con la misma descripción en
      mayúsculas y sin el espacio final: normaliza a la misma clave, así
      que el **id no se mueve** (medido: `instrumento == 1` en los dos) y
      lo único que cambia es `instrumento_raw`.

    `ayuda_supera_importe` no se puede aislar desde el crudo -- es una
    función pura de `importe` y `ayuda_equivalente`, y no hay ningún valor
    que la mueva a ella sola. Lo cierra
    `TestFilaHashCubreTodosLosValoresNormalizados`, abajo, que es
    estructural en vez de por mutante. **Esto no es la justificación que
    daba el report de la ronda 2** ("ambos ya están cubiertos
    independientemente en el hash"): esa frase era falsa medida --
    `ayuda_equivalente` sólo estaba cubierta porque su mutante volteaba la
    bandera que la frase daba por redundante."""

    @pytest.mark.parametrize(
        "campo,valor_mutado",
        [
            ("importe", 2000.0),
            # N-1: 800,0 y no 2000,0 -- mueve ayuda_equivalente sin voltear
            # ayuda_supera_importe (sigue siendo False, como en la base).
            ("ayudaEquivalente", 800.0),
            ("beneficiario", "B12345674 OTRA SOCIEDAD DISTINTA SL"),  # nif y raw distintos
            ("instrumento", "GARANTÍA"),  # instrumento e instrumento_raw distintos
            # N-1: mismo id (normaliza igual), sólo instrumento_raw distinto.
            ("instrumento", "SUBVENCIÓN Y ENTREGA DINERARIA SIN CONTRAPRESTACIÓN"),
            ("fechaConcesion", "2026-06-15"),
            ("fechaAlta", "2026-06-16"),
            ("tieneProyecto", True),
            ("codConcesion", "SB-MUTADO-9999"),
            ("idConvocatoria", 999999),
            ("numeroConvocatoria", "MUTADO-9999"),
            ("convocatoria", "CONVOCATORIA MUTADA"),
            ("descripcionCooficial", "DESCRIPCION MUTADA"),
            ("nivel1", "NIVEL1 MUTADO"),
            ("nivel2", "NIVEL2 MUTADO"),
            ("nivel3", "NIVEL3 MUTADO"),
            ("codigoInvente", "COD-MUTADO"),
            ("urlBR", "https://ejemplo.mutado/y"),
            ("idPersona", 999),
            ("id", 2),
        ],
    )
    def test_cambiar_un_campo_del_crudo_mueve_fila_hash(self, campo, valor_mutado):
        instrumentos = _instrumentos()
        base = _registro_base_determinista()
        mutado = copy.deepcopy(base)
        mutado[campo] = valor_mutado
        assert mutado[campo] != base[campo]  # la mutación tiene que ser real

        r_base = parsear(base, instrumentos=instrumentos)
        r_mutado = parsear(mutado, instrumentos=instrumentos)

        assert isinstance(r_base, Concesion) and isinstance(r_mutado, Concesion)
        assert r_base.fila_hash != r_mutado.fila_hash, (
            f"cambiar {campo!r} de {base[campo]!r} a {valor_mutado!r} no "
            f"movió fila_hash: ese campo no está contribuyendo al hash de "
            f"los valores normalizados"
        )


class TestFilaHashCubreTodosLosValoresNormalizados:
    """Re-revisión, N-1: la mitad estructural de la misma guarda.

    `TestFilaHashDependeDeCadaCampoNormalizado`, arriba, ataca el problema
    por mutante: cambia un campo del crudo y exige que `fila_hash` se
    mueva. Esa técnica tiene un límite duro, y N-1 lo encontró:
    **`ayuda_supera_importe` no es un campo del crudo**, es una función
    pura de `importe` y `ayuda_equivalente` (`ayuda > importe`), así que
    no existe ningún valor que la mueva a ella sola. Ningún mutante del
    crudo puede aislarla.

    Este test la cierra por el otro lado, sin monkeypatch y sin escenario
    fabricado: espía el serializador canónico mientras `parsear` corre, y
    exige que el diccionario que de verdad entra en `fila_hash` lleve
    **exactamente** los campos de `Concesion` menos los dos hashes -- ni
    uno menos (un campo que dejó de contribuir) ni uno más.

    No es `X == X`: el lado izquierdo se mide ejecutando `parsear` de
    verdad y mirando qué se hashea; el lado derecho sale de la declaración
    de `Concesion`, que a su vez está atada a `CREATE TABLE concesion` por
    `TestColumnasDeDominioCoincidenConLaMigracion`. La cadena completa es
    "migración -> Concesion -> lo que se hashea".

    Medido (ronda 4, barrido de las 22 omisiones de un solo campo -- y
    re-medido en la limpieza de integración de la unidad 4, que encontró
    que la cifra de la ronda 4 estaba mal contada): este test es el
    **único** que se pone rojo al omitir `ayuda_supera_importe` **o**
    `beneficiario_raw` -- son **20 de 22** campos, no 21, los que son
    redundantes con los mutantes de arriba.

    `beneficiario_raw` se cuela por el mismo mecanismo que
    `ayuda_supera_importe`, aunque por una razón distinta: el único mutante
    que lo toca (`("beneficiario", ...)`, en
    `TestFilaHashDependeDeCadaCampoNormalizado`) cambia a la vez
    `nif_beneficiario` -- el prefijo NIF que `_extraer_nif` reconoce en el
    nuevo valor es distinto del de la base --, así que `fila_hash` se
    mueve por la contribución de `nif_beneficiario` sin que
    `beneficiario_raw` tenga que aportar nada. Omitir `beneficiario_raw`
    del payload no baja ese mutante: sigue en verde, porque lo que lo hace
    fallar (`nif_beneficiario`) sigue intacto en el hash. Sólo este test
    estructural lo nota.

    Medido de verdad, no supuesto: para cada uno de los 22 campos se quitó
    esa clave del payload de `fila_hash` (con un `del` justo después de
    construir `valores_hasheables`, antes de hashear) y se corrió la tanda
    de este fichero. Para 20 campos la tanda cae con **2** fallos (este
    test y al menos uno de los mutantes de arriba); para `beneficiario_raw`
    y `ayuda_supera_importe` cae con exactamente **1** -- éste. Esa
    redundancia de 20 es deliberada -- un mutante que dejase de tener
    dientes (que es exactamente lo que pasó con `ayuda_equivalente` en la
    ronda 4) no abriría un agujero, sólo lo dejaría cubierto por un solo
    test -- pero afirmar "21" en vez de "20" era una cifra sin medir: nunca
    se comprobó `beneficiario_raw` por separado de `nif_beneficiario`."""

    def test_el_payload_de_fila_hash_lleva_exactamente_los_valores_normalizados(self, monkeypatch):
        # Unidad 4, limpieza de integración: `serializar_canonico` se movió
        # de `boe_agent.db.paginas_redactadas` a `boe_agent.dominio.canonico`, y `parsear` llama a
        # `canonico.serializar_canonico` (cualificado, no importado por
        # nombre) -- ver `parseo/concesiones.py`. El espía tiene que
        # apuntar a donde vive la función *ahora*: espiar
        # `paginas_redactadas` seguiría
        # importando sin fallar, pero dejaría de ver ninguna llamada,
        # porque `parsear` ya no pasa por `paginas_redactadas` en absoluto.
        from boe_agent.dominio import canonico

        serializar_real = canonico.serializar_canonico
        payloads: list[object] = []

        def espia(objeto):
            payloads.append(objeto)
            return serializar_real(objeto)

        monkeypatch.setattr(canonico, "serializar_canonico", espia)

        registro = _registro_base_determinista()
        resultado = parsear(copy.deepcopy(registro), instrumentos=_instrumentos())

        assert isinstance(resultado, Concesion)
        # `parsear` serializa dos veces: el crudo (content_hash) y los
        # valores normalizados (fila_hash). No se asume cuál va primero.
        assert len(payloads) == 2, (
            f"se esperaban dos serializaciones (content_hash y fila_hash) y "
            f"hubo {len(payloads)}"
        )
        claves_por_payload = [set(p[0]) for p in payloads]

        esperados = set(Concesion._fields) - {"content_hash", "fila_hash"}
        assert len(esperados) == 22  # las 24 de Concesion menos los dos hashes
        assert esperados in claves_por_payload, (
            f"ninguno de los dos payloads serializados lleva exactamente los "
            f"22 valores normalizados.\n"
            f"  faltan en algún payload: "
            f"{[sorted(esperados - c) for c in claves_por_payload]}\n"
            f"  sobran en algún payload: "
            f"{[sorted(c - esperados) for c in claves_por_payload]}"
        )
        # Y el otro payload es el crudo, para confirmar que el espía cazó
        # las dos llamadas y no estamos emparejando la equivocada.
        assert set(registro) in claves_por_payload, (
            "el payload del crudo (content_hash) no aparece: el espía no "
            "está viendo las dos llamadas que se cree que ve"
        )


class TestImportesNoFinitos:
    """Revisión, S-1/S-2 (Critical/Important): `NaN` e `Infinity` llegan de
    punta a punta -- `json.loads` de la librería estándar los acepta
    desnudos (`json.loads('{"importe": NaN}')` -> `nan`) y
    `l0_paginas.contenido` es `text`, no `jsonb`, así que nada los filtra
    antes de `parsear`. Antes del arreglo: `Decimal('NaN') < 0` lanza
    `decimal.InvalidOperation` (rompe el contrato "no lanza salvo
    PersonaFisicaEnL1"), y `Decimal('Infinity') < 0` es `False`, así que
    el infinito positivo pasaba la guarda como importe "válido". Un
    importe tiene que ser un número finito.

    Ronda 3: la etiqueta cambió de `INVARIANTE_TIPO` a
    `INVARIANTE_VALOR_FUERA_DE_RANGO`. `NaN`/`Infinity`/`-Infinity` son
    `Decimal` perfectamente válidos -- `Decimal(str(float('nan')))` no
    lanza nada -- así que el tipo nunca fue el problema; es el valor el
    que la migración rechaza (`CONSTRAINT concesion_importes_no_negativos`,
    que exige finito además de no negativo)."""

    @pytest.mark.parametrize("valor", [float("nan"), float("inf"), float("-inf")])
    def test_importe_no_finito_va_a_cuarentena_no_lanza(self, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "importe" in resultado.detalle

    @pytest.mark.parametrize("valor", [float("nan"), float("inf"), float("-inf")])
    def test_ayuda_equivalente_no_finita_va_a_cuarentena_no_lanza(self, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["ayudaEquivalente"] = valor

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "ayudaEquivalente" in resultado.detalle


#: Un entero con más dígitos de los que Python 3.12 admite convertir a
#: texto (`sys.get_int_max_str_digits()`, por defecto 4300 -- límite de
#: seguridad, CVE-2020-10735): `str(_ENTERO_GIGANTE)` lanza `ValueError`.
_ENTERO_GIGANTE = 10**5000


class TestImporteEnteroGigante:
    """Quinta vía de la misma familia que `TestImportesNoFinitos` y
    `TestSustitutoUtf16Solitario`, medida por la revisión del almacén: un
    valor que la fuente puede mandar y que hace SALTAR al parser en vez
    de producir una cuarentena.

    `_a_decimal` hacía `Decimal(str(valor))`. Si `importe`/
    `ayudaEquivalente` llegan como un `int` de más de
    `sys.get_int_max_str_digits()` dígitos, `str(valor)` -- Python 3.12,
    límite de seguridad -- lanza `ValueError` **antes** de que exista
    ningún `Decimal` que examinar. Antes de este arreglo, eso rompía el
    contrato "no lanza nada salvo `PersonaFisicaEnL1`" y abortaba la
    ventana entera, exactamente como el `NaN`/`Infinity` de la ronda 2 y
    el sustituto UTF-16 de la ronda anterior.

    `INVARIANTE_VALOR_FUERA_DE_RANGO`, por el mismo criterio congelado:
    el tipo (`int`) es correcto, es el VALOR el que no se puede procesar.

    El orden importa aquí de una forma que no importaba en los otros dos
    casos: la conversión falla ANTES de que el código pueda mirar el
    valor (no hay manera de comprobar "¿es demasiado grande?" sin
    intentar -- y arriesgarse a fallar en -- la propia conversión a
    texto), así que el arreglo tiene que vivir en el mismo sitio que la
    conversión, no en una comprobación previa aparte."""

    def test_importe_entero_gigante_va_a_cuarentena_no_lanza(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = _ENTERO_GIGANTE

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "importe" in resultado.detalle

    def test_ayuda_equivalente_entero_gigante_va_a_cuarentena_no_lanza(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["ayudaEquivalente"] = _ENTERO_GIGANTE

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "ayudaEquivalente" in resultado.detalle

    def test_un_entero_gigante_en_idpersona_tambien_va_a_cuarentena_no_lanza(self):
        # `id`/`idConvocatoria`/`idPersona` nunca pasan por
        # `_importe_o_cuarentena` -- son enteros de verdad, no importes --
        # pero un `int` no tiene límite de tamaño como TIPO, así que uno
        # gigante pasa el `isinstance(valor, int)` de
        # `_CAMPOS_ENTEROS_OBLIGATORIOS` sin más, y sólo revienta más
        # adelante, al calcular `content_hash` (`json.dumps` sufre el
        # mismo límite de conversión). Cubre el mismo hueco que el
        # sustituto UTF-16 -- cualquier campo del crudo, no sólo los que
        # el parser convierte activamente -- ahora también para enteros.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["idPersona"] = _ENTERO_GIGANTE

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "idPersona" in resultado.detalle

    def test_un_entero_gigante_en_id_de_una_persona_fisica_sigue_lanzando_persona_fisica(
        self,
    ):
        # Hallazgo del barrido "toda conversión puede fallar": el mensaje
        # de `PersonaFisicaEnL1` interpola `registro.get('id')!r`. Si `id`
        # es un entero gigante, `repr(id)` sufre el mismo límite de
        # conversión que `str(id)` -- y antes de este arreglo, ESE
        # `ValueError` se comía el `PersonaFisicaEnL1` que se estaba
        # construyendo: una persona física real habría subido como
        # `ValueError` en vez de `PersonaFisicaEnL1`, y quien capture
        # específicamente `PersonaFisicaEnL1` (Global Constraint 1) nunca
        # se habría enterado.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "***1234** NOMBRE ENMASCARADO"
        registro["id"] = _ENTERO_GIGANTE

        with pytest.raises(PersonaFisicaEnL1):
            parsear(registro, instrumentos=instrumentos)


class TestSustitutoUtf16Solitario:
    """Ronda de revisión: un sustituto UTF-16 solitario (`'\\udcff'`, un
    code point del rango D800-DFFF sin pareja) es un `str` de Python
    perfectamente legal -- `json.loads` no lo rechaza, así que llega de
    punta a punta desde la fuente si BDNS lo manda como escape `\\uXXXX`
    huérfano -- pero no es un carácter Unicode válido:
    `str.encode('utf-8')` lo rechaza con `UnicodeEncodeError`.
    `canonico.serializar_canonico` (`json.dumps`) no lo nota; `canonico.
    hash_canonico`, que sí codifica a UTF-8, es donde revienta. Antes de
    este arreglo, revienta dentro de `parsear` -- reproducido y
    confirmado en rojo antes de arreglarlo --, rompiendo el contrato "no
    lanza nada salvo `PersonaFisicaEnL1`" y abortando la ventana entera:
    la misma familia que el `NaN`/`Infinity` de la ronda 2.
    `INVARIANTE_VALOR_FUERA_DE_RANGO`, por el mismo criterio: el tipo
    (`str`) es correcto, es el VALOR el que no se puede serializar."""

    def test_sustituto_solitario_en_beneficiario_va_a_cuarentena_no_lanza(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "J44511038 NOMBRE CON \udcff SUSTITUTO"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "beneficiario" in resultado.detalle

    def test_sustituto_solitario_en_un_campo_de_texto_cualquiera_tambien_se_detecta(self):
        # El sustituto no tiene por qué venir en beneficiario -- content_hash
        # hashea el registro CRUDO entero, así que cualquier campo de texto
        # (incluidos los que el parser nunca valida por sí mismo, como
        # descripcionCooficial) puede reventar la serialización igual.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["descripcionCooficial"] = "DESCRIPCIÓN CON \udcff SUSTITUTO"

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "descripcionCooficial" in resultado.detalle

    def test_sustituto_solitario_no_impide_detectar_una_persona_fisica_antes(self):
        # El orden de clasificación no cambia: si el registro ya iba a
        # lanzar PersonaFisicaEnL1 (comprobado mucho antes de llegar a los
        # hashes), el sustituto solitario en otro campo no lo esconde ni
        # lo adelanta.
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["beneficiario"] = "***1234** NOMBRE ENMASCARADO"
        registro["descripcionCooficial"] = "DESCRIPCIÓN CON \udcff SUSTITUTO"

        with pytest.raises(PersonaFisicaEnL1):
            parsear(registro, instrumentos=instrumentos)


class TestValoresAnidadosNoEnumerablesPorElEscaneo:
    """Segunda ronda de revisión: la propia auditoría "toda conversión
    cubierta" era incompleta, y se demostró en vivo, no se supuso.
    `_primer_campo_no_serializable` sólo mira los valores de PRIMER NIVEL
    de `registro` -- no recorre listas ni diccionarios anidados. Un campo
    del crudo que sea una lista con un entero gigante dentro, o un
    diccionario con un sustituto UTF-16 anidado, pasa el escaneo sin que
    nada lo note, y `parsear` revenía sin capturar -- `ValueError` o
    `UnicodeEncodeError` -- exactamente en las dos llamadas de hash que
    esa comprobación existía para proteger. Reproducido y confirmado en
    rojo antes de arreglarlo (ver el report para la salida exacta).

    La causa raíz, y por qué el arreglo no es "recorrer también las
    listas": `_primer_campo_no_serializable` PREDICE por adelantado qué
    va a fallar, y predecir exige enumerar -- exactamente la técnica que
    esta unidad ya ha demostrado, varias veces, que no se puede hacer
    completa (contype='c', los cinco tipos de restricción, el 21 en vez
    de 20...). El espejo del almacén (`db/concesiones_versionadas.py`) resolvió el mismo
    problema con DOS capas: el espejo nombrado -- rápido, con buen
    diagnóstico, para lo que sí se puede enumerar -- y un fondo de red
    por debajo que atrapa la CLASE entera (`except DataError`) para lo
    que ninguna lista puede prever. Aquí es igual: el escaneo por campo
    se queda (da el nombre del campo cuando puede), y debajo se añade un
    `except (ValueError, UnicodeEncodeError)` acotado a las dos llamadas
    de hash -- no un `except` general, que seguiría dejando subir un bug
    de programación real."""

    def test_una_lista_con_un_entero_gigante_dentro_va_a_cuarentena_no_lanza(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["campoNoEscalar"] = [_ENTERO_GIGANTE]

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO

    def test_un_diccionario_con_un_sustituto_solitario_dentro_va_a_cuarentena_no_lanza(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["campoNoEscalar"] = {"x": "foo\udcffbar"}

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)
        assert resultado.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO


class TestNoLanzaSalvoPersonaFisica:
    """Revisión, Q-7 (Important): el nombre de esta clase promete que
    `parsear` nunca lanza salvo `PersonaFisicaEnL1`, pero el único test que
    tenía antes ejercitaba el camino de `_CAMPOS_OBLIGATORIOS`
    (`importe = None`), no ninguno de los caminos que de verdad pueden
    lanzar (`Decimal`, `date.fromisoformat`, `.split()`/`.upper()` sobre
    `beneficiario`). Batería de registros patológicos, uno por tipo de
    dato imposible en cada campo con lógica propia -- ninguno debe lanzar
    nunca."""

    @pytest.mark.parametrize(
        "campo,valor",
        [
            ("importe", None),
            ("importe", "no es un número"),
            ("importe", float("nan")),
            ("importe", float("inf")),
            ("importe", float("-inf")),
            ("importe", [1, 2, 3]),
            ("importe", {"no": "es un número"}),
            ("ayudaEquivalente", float("nan")),
            ("ayudaEquivalente", float("inf")),
            ("ayudaEquivalente", "texto"),
            ("tieneProyecto", "false"),
            ("tieneProyecto", 1),
            ("tieneProyecto", None),
            ("fechaConcesion", "no es una fecha"),
            ("fechaConcesion", "2026-13-40"),
            ("fechaConcesion", 20260903),
            ("fechaConcesion", None),
            ("fechaAlta", "no es una fecha"),
            ("instrumento", "un instrumento que no existe"),
            ("instrumento", None),
            ("beneficiario", "   "),
            ("beneficiario", 12345),
            ("beneficiario", None),
            ("idPersona", None),
            ("codConcesion", None),
        ],
    )
    def test_ningun_registro_patologico_lanza_salvo_persona_fisica(self, campo, valor):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro[campo] = valor

        # No debe lanzar NADA -- si lo hace, pytest deja pasar la excepción
        # y este test falla con esa excepción como motivo, que es
        # exactamente lo que S-1 pedía poder ver.
        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, (Concesion, RegistroEnCuarentena))

    def test_un_registro_malformado_vuelve_como_cuarentena_no_como_excepcion(self):
        instrumentos = _instrumentos()
        registro = _plantilla()
        registro["importe"] = None

        resultado = parsear(registro, instrumentos=instrumentos)

        assert isinstance(resultado, RegistroEnCuarentena)


class TestPurezaEstructural:
    """Revisión, Q-14 (Minor) / S-3 (Important): la Global Constraint 3
    del proyecto pide que la ausencia de un cliente HTTP sea "una
    propiedad estructural, no una promesa". Antes de este test no había
    ninguna guarda que la comprobara -- y por eso el docstring del módulo
    pudo afirmar "no importa httpx" durante toda la ronda de arreglo 1 sin
    que nada lo contradijese, cuando en realidad era falso (medido
    entonces: importaba `httpx`, `boe_agent.red.cliente` y `psycopg` de forma
    transitiva, vía `es_persona_fisica` de `bdns` y
    `paginas_redactadas.serializar_canonico`/`hash_canonico`).

    **Primera fuga cerrada en la limpieza de integración de la unidad 4.**
    `serializar_canonico`/`hash_canonico` se movieron de `boe_agent.db.paginas_redactadas`
    (que arrastra `psycopg`) a `boe_agent.dominio.canonico` (sin dependencias
    fuera de la librería estándar). Desde entonces y hasta la
    consolidación del predicado de la máscara, este test seguía marcado
    `xfail(strict=True)`: `httpx`/`boe_agent.red.cliente` seguían cargando de
    forma transitiva, porque `from boe_agent.fuentes.bdns import
    es_persona_fisica` arrastraba `fuentes/bdns.py`, que hace `from
    boe_agent.red.cliente import Cliente, RespuestaInvalida`.

    **Segunda fuga cerrada en la consolidación del predicado de la
    máscara.** La única razón por la que este módulo necesitaba
    `fuentes.bdns` era su definición de "qué es la máscara de BDNS" --
    reutilizada, no reescrita, para que el filtro de alcance y este parser
    no pudieran divergir en silencio (el mismo Critical, C-1, que motivó
    la consolidación: la definición vivía copiada en tres sitios y dejó
    de coincidir sin que nada avisara). Esa definición se movió a
    `boe_agent.dominio.mascara` -- sin dependencias fuera de la librería
    estándar, igual que `boe_agent.dominio.canonico` -- así que este módulo ya no
    tiene ningún motivo para importar `fuentes.bdns`. Con las dos fugas
    cerradas, `xfail` deja de describir la realidad y se retira: el
    `XPASS` que habría producido dejarlo puesto es la señal exacta de que
    tocaba quitarlo, no de que algo se rompió.

    Este test importa el módulo en un **subproceso limpio** (no en el
    proceso de pytest, que para cuando llega aquí ya ha importado media
    librería estándar del proyecto por otras razones) y mira `sys.modules`
    justo después."""

    def test_importar_el_modulo_no_carga_httpx_ni_boe_agent_http_ni_psycopg(self):
        codigo = (
            "import sys\n"
            "import boe_agent.parseo.concesiones\n"
            "prohibidos = sorted(\n"
            "    m for m in ('httpx', 'boe_agent.red.cliente', 'psycopg') if m in sys.modules\n"
            ")\n"
            "print(','.join(prohibidos))\n"
        )
        resultado = subprocess.run(
            [sys.executable, "-c", codigo],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert resultado.returncode == 0, (
            f"el subproceso de verificación falló antes de poder comprobar "
            f"nada: stderr={resultado.stderr!r}"
        )
        cargados = resultado.stdout.strip()
        assert cargados == "", f"módulos prohibidos cargados transitivamente: {cargados}"


class TestElRecorteDeColumnasNoSeDejaEnganarPorUnComentario:
    """Unidad 5, ronda de arreglo 2 (Menor 1). `_columnas_con_nulabilidad`
    localiza el `CREATE TABLE` y recorta el bloque **contando
    paréntesis**. Hasta este arreglo lo hacía sobre el texto crudo, y eso
    lo rompía en las dos direcciones -- las dos medidas sobre
    `0007_l1_concesiones.sql` real, no inventadas:

    - **falso rojo**: un comentario que cita la cabecera de la tabla
      secuestra el `index` y la atadura pasa de 27 columnas a 0;
    - **falso verde**: un paréntesis de cierre suelto en prosa normal
      cierra el recuento antes de tiempo, la atadura pasa a 19 columnas y
      las 8 que van detrás desaparecen **sin que nada se ponga rojo**.

    Es la misma forma que el Crítico de la unidad 5 -- un comentario
    derrota una guarda de texto -- y era el cuarto gemelo que la
    consolidación de `migracion_texto` había dejado fuera.

    Estos tests no tocan ninguna migración: construyen el SQL aquí, con
    las dos trampas, y le preguntan a la función."""

    _TABLA = (
        "CREATE TABLE ejemplo (\n"
        "  primera   text    NOT NULL,\n"
        "  segunda   integer,\n"
        "  tercera   boolean NOT NULL,\n"
        "  CONSTRAINT ejemplo_primera_no_vacia CHECK (primera <> '')\n"
        ");\n"
    )

    def test_las_tres_columnas_sin_trampa(self):
        assert _columnas_de_tabla(self._TABLA, "ejemplo") == {
            "primera",
            "segunda",
            "tercera",
        }

    def test_un_comentario_que_cita_la_cabecera_no_secuestra_el_recorte(self):
        sql = "-- Ojo: aquí se define CREATE TABLE ejemplo ( ... )\n" + self._TABLA
        assert _columnas_de_tabla(sql, "ejemplo") == {"primera", "segunda", "tercera"}

    def test_un_parentesis_suelto_en_prosa_no_cierra_el_bloque_antes_de_tiempo(self):
        """La dirección peligrosa: ésta no hace ruido. Sin el arreglo,
        `tercera` desaparece de la atadura y la migración podría perder
        esa columna sin que ningún test lo viera."""
        sql = self._TABLA.replace(
            "  tercera   boolean NOT NULL,",
            "  -- Nota: ver el apartado c) de 05-scope-rules.md.\n"
            "  tercera   boolean NOT NULL,",
        )
        assert _columnas_de_tabla(sql, "ejemplo") == {"primera", "segunda", "tercera"}
