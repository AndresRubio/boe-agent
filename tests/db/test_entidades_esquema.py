"""Tests del esquema de la dimensión de entidades (`entidad`,
`entidad_nombre`): las restricciones que protegen sus invariantes, con el
mismo patrón que `tests/db/test_concesiones_versionadas_esquema.py` -- donde el criterio es "una
guarda existe", el test comprueba que la guarda **rechaza**, nombrando la
restricción exacta, no sólo que "algo falló".

Esta tarea es sólo el esquema (`migraciones/0008_entidades.sql`): todavía
no existe ningún módulo Python que envuelva estas dos tablas, así que
todos los INSERT de este fichero son crudos, con `conn.execute`
directamente. Es el mismo motivo que `test_conteos.py::
test_la_bd_rechaza_un_cero_sin_pasar_por_el_modulo`: la guarda que se
prueba es la de la COLUMNA, no la de ningún `if` que aún no existe.

**De dónde salen los valores.** Ninguno es inventado donde había uno
medido (`_constraints.md` 6, y el aviso del PLAN sobre criterios que no
tienen instancia natural):

- `Q2866001G` es Cruz Roja Española: 5.867 concesiones en el histórico
  completo, 133 grafías, un solo `idPersona` -- el criterio de aceptación
  de la unidad.
- `U02560001` es una UTE real con 180 concesiones: la población que
  ejercita `es_ute` sin fabricar el prefijo, que es justamente el único
  dato que la bandera lee.
- `6276670` es el `idPersona` de `000001045470 RYANAIR LTD`, el mayor
  beneficiario sin NIF español de la muestra (114 concesiones), y el
  ejemplo con nombre y apellidos de por qué el cubo sin NIF no se funde.
- Los identificadores rechazados (`I20001568`, `FR381624139`,
  `J-07517430-5`, `U800349X`) son los cuatro verbatim del cubo sin NIF
  medido, no formas inventadas para que el test tenga algo que rechazar.

Lo que este fichero NO es: un test de aceptación sobre una población. Aquí
se insertan filas a mano para preguntarle a la base qué acepta. La cuota
de no atribuidos y la bandera de UTE **sobre una población** son criterios
de las tareas de proyección y cobertura, y esas sí tienen que declarar de
dónde sale la población que las ejercita."""

import string

import psycopg
import pytest

from boe_agent.dominio import nif as modulo_nif
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

#: Los 36 primeros caracteres posibles de un identificador, para barrer sin
#: mantener ninguna lista de letras "buenas" a mano.
_ALFABETO_Y_DIGITOS = list(string.ascii_uppercase) + list(string.digits)


def _es_forma_publicada(valor: str) -> bool:
    """El oráculo: ¿reconoce `boe_agent.dominio.nif` este valor como una de las
    tres formas de NIF español publicadas?

    Se llama a las tres expresiones regulares del módulo y no se
    reescriben aquí -- por el mismo motivo por el que existe
    `boe_agent.dominio.nif`: una copia local se comportaría igual hasta el día en
    que divergiera."""
    return bool(
        modulo_nif.DNI.match(valor)
        or modulo_nif.NIE.match(valor)
        or modulo_nif.CIF.match(valor)
    )


@pytest.fixture
def conn(conexion_bd):
    """Conexión con las migraciones aplicadas (0001..0008)."""
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


# --- `entidad` ---------------------------------------------------------------

#: Una entidad válida completa. Cada test parte de esto y sólo cambia lo
#: que quiere romper, para que una fila rechazada se rechace por la
#: restricción bajo prueba y no por accidente. `clave`, `forma_juridica` y
#: `es_ute` NO aparecen: son columnas generadas y un INSERT que las nombre
#: es un error (ver `TestEntidadColumnasGeneradas`).
ENTIDAD_VALIDA = {
    "nif": "Q2866001G",
    "id_persona": 5543201,
    "nombre_preferido": "CRUZ ROJA ESPANOLA",
    "nombre_preferido_fuente": "bdns",
}

#: La otra procedencia: una organización sin NIF español extraíble, keyed
#: por el `idPersona` de la fuente. Valores reales de `000001045470
#: RYANAIR LTD` (114 concesiones, el mayor no atribuido medido).
ENTIDAD_SIN_NIF = {
    "nif": None,
    "id_persona": 6276670,
    "nombre_preferido": "RYANAIR LTD",
    "nombre_preferido_fuente": "bdns",
}


def _insertar_entidad(conn, con_grafia: bool = True, **overrides) -> None:
    """Una entidad COMPLETA: la fila de `entidad` y la grafía observada de
    la que sale su `nombre_preferido`.

    Las dos cosas, y no sólo la primera, desde la ronda de arreglo 1: con
    `entidad_nombre_preferido_observado` una entidad sin ninguna grafía ya
    no es escribible -- el `COMMIT` la rechaza --, así que "insertar una
    entidad válida" pasa a significar esto. `con_grafia=False` escribe
    sólo la fila de `entidad`, para los tests que precisamente quieren ver
    fallar esa restricción."""
    fila = {**ENTIDAD_VALIDA, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO entidad ({', '.join(columnas)}) VALUES ({placeholders})", fila
    )
    if con_grafia:
        conn.execute(
            "INSERT INTO entidad_nombre "
            "  (entidad_clave, nombre_raw, fuente, veces) "
            "SELECT clave, nombre_preferido, nombre_preferido_fuente, 1 "
            "FROM entidad WHERE nombre_preferido = %(nombre_preferido)s",
            fila,
        )


def _clave_de(conn, nombre_preferido: str) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT clave FROM entidad WHERE nombre_preferido = %s",
            (nombre_preferido,),
        )
        (clave,) = cur.fetchone()
    return clave


def _contar_entidades(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM entidad")
        (n,) = cur.fetchone()
    return n


@pytest.mark.db
class TestEntidadClaveDeDosProcedencias:
    """La decisión portante de `0008`: `entidad` ya no está keyed por NIF
    (PLAN, decisión O2 del propietario), porque 198 de 29.413
    organizaciones medidas (0,673 %) no traen NIF español extraíble y
    fundirlas en una entidad sintética por fuente borraría 31 entidades
    que la propia BDNS separa 1:1 por `idPersona`."""

    def test_una_entidad_con_nif_se_clava_por_el_nif(self, conn):
        _insertar_entidad(conn)
        conn.commit()
        assert _clave_de(conn, "CRUZ ROJA ESPANOLA") == "nif:Q2866001G"

    def test_una_entidad_sin_nif_se_clava_por_su_id_persona(self, conn):
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        assert _clave_de(conn, "RYANAIR LTD") == "idp:6276670"

    def test_con_las_dos_cosas_manda_el_nif(self, conn):
        """El `CASE` prioriza el NIF, y no es indiferente: `idPersona` es un
        id interno de BDNS sin contrato público que BOE no publica. Si la
        rama se eligiera al revés, la misma entidad cambiaría de clave el
        día que apareciera por el otro libro."""
        _insertar_entidad(conn, nif="Q2866001G", id_persona=5543201)
        conn.commit()
        assert _clave_de(conn, "CRUZ ROJA ESPANOLA") == "nif:Q2866001G"

    def test_sin_nif_y_sin_id_persona_no_hay_clave_que_valer(self, conn):
        """Sin ninguna de las dos procedencias la expresión de `clave` da
        NULL y la PRIMARY KEY la rechaza. Es a propósito la PK quien lo
        dice y no un CHECK al lado: PostgreSQL comprueba los NOT NULL de
        columna antes que las CHECK de tabla, así que ese CHECK no llegaría
        a evaluarse nunca -- una guarda que no puede fallar."""
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insertar_entidad(conn, nif=None, id_persona=None)
        assert excinfo.value.diag.column_name == "clave"
        conn.rollback()

    def test_ninguna_procedencia_fabrica_un_nif(self, conn):
        """La contrapartida de lo anterior, y la restricción número uno de
        esta tarea: la entidad sin NIF **no lleva NIF**, no lleva uno
        inventado. Un valor con forma de clave publicada que nadie publicó
        es exactamente la clase de dato que este proyecto existe para no
        crear."""
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT nif, forma_juridica, es_ute FROM entidad")
            assert cur.fetchall() == [(None, None, None)]


@pytest.mark.db
class TestEntidadClaveNoEsAmbigua:
    """La exigencia que el brief de esta tarea pide **demostrar**, no
    afirmar: dos entidades distintas no pueden colisionar, y la misma
    entidad no puede producir dos claves."""

    def test_los_dos_espacios_de_clave_son_disjuntos_por_construccion(self, conn):
        """Las dos ramas se separan por un PREFIJO FIJO, no por un
        separador. Ésa es la diferencia que hace la demostración trivial en
        vez de condicional: un esquema con separador (`a|b` frente a `ab|`)
        colisiona en cuanto una parte puede contener el separador, y habría
        que demostrar que no puede. Aquí `'nif:' || x` y `'idp:' || y`
        difieren en el primer carácter **para todo x e y**.

        El caso adversario concreto: un `idPersona` que rinde el mismo
        texto que la parte numérica de un NIF."""
        _insertar_entidad(conn, nif="J44511038", nombre_preferido="CON NIF")
        _insertar_entidad(
            conn, nif=None, id_persona=44511038, nombre_preferido="SIN NIF"
        )
        conn.commit()

        assert _clave_de(conn, "CON NIF") == "nif:J44511038"
        assert _clave_de(conn, "SIN NIF") == "idp:44511038"
        with conn.cursor() as cur:
            cur.execute("SELECT count(DISTINCT clave), count(*) FROM entidad")
            assert cur.fetchone() == (2, 2)

    def test_ningun_nif_legitimo_puede_alcanzar_el_espacio_de_id_persona(self, conn):
        """La otra mitad: un `nif` que empezara literalmente por `idp:`
        pondría un valor en el espacio ajeno. No puede existir, y lo impide
        la forma del NIF antes incluso que el prefijo."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nif="idp:6276670")
        assert (
            excinfo.value.diag.constraint_name == "entidad_nif_es_una_forma_publicada"
        )
        conn.rollback()

    def test_la_misma_entidad_no_puede_entrar_dos_veces_con_otro_nombre(self, conn):
        """"La misma entidad no produce dos claves" tiene un reverso que sí
        se puede observar: la misma entidad produce **la misma** clave, y
        por tanto choca consigo misma. Aquí el segundo INSERT trae otra
        grafía del nombre -- exactamente lo que pasa con las 133 de
        `Q2866001G` -- y la PK lo rechaza en vez de crear una segunda
        entidad."""
        _insertar_entidad(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_entidad(conn, nombre_preferido="CREU ROJA ESPANYOLA")
        assert excinfo.value.diag.constraint_name == "entidad_pkey"
        conn.rollback()
        assert _contar_entidades(conn) == 1

    def test_la_misma_entidad_con_nif_y_sin_el_no_puede_partirse_en_dos(self, conn):
        """El único hueco que le quedaba a "la misma entidad no produce dos
        claves": que llegara una vez con NIF (`nif:X`) y otra sin él
        (`idp:N`), con el mismo `idPersona`. Lo cierra
        `entidad_id_persona_unico`, no la PK -- las dos claves son
        distintas y la PK las aceptaría encantada."""
        _insertar_entidad(conn, nif="Q2866001G", id_persona=5543201)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_entidad(
                conn, nif=None, id_persona=5543201, nombre_preferido="LA MISMA, SIN NIF"
            )
        assert excinfo.value.diag.constraint_name == "entidad_id_persona_unico"
        conn.rollback()
        assert _contar_entidades(conn) == 1


@pytest.mark.db
class TestEntidadColumnasGeneradas:
    """`clave`, `forma_juridica` y `es_ute` son
    `GENERATED ALWAYS ... STORED`: no hay ningún valor que quien inserta
    pueda escribir mal. Es la versión fuerte del recurso que `0007` usa en
    `concesion_bandera_coherente` -- allí un CHECK comprueba que el valor
    escrito coincide; aquí no hay valor que escribir."""

    @pytest.mark.parametrize(
        "columna,valor",
        [("clave", "nif:OTRA-COSA"), ("forma_juridica", "X"), ("es_ute", True)],
    )
    def test_no_se_puede_escribir_una_columna_generada(self, conn, columna, valor):
        with pytest.raises(psycopg.errors.GeneratedAlways):
            _insertar_entidad(conn, **{columna: valor})
        conn.rollback()

    def test_forma_juridica_es_la_letra_del_nif_tal_cual(self, conn):
        _insertar_entidad(conn, nif="Q2866001G")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT forma_juridica, es_ute FROM entidad")
            assert cur.fetchone() == ("Q", False)

    def test_una_ute_real_levanta_la_bandera(self, conn):
        """`U02560001` es una UTE con 180 concesiones reales en la fuente.
        Las UTEs son 5 de 29.413 organizaciones medidas (0,017 %), 32 veces
        más raras que el `4/726` que dice `03-entidades.md`: la bandera se
        ejercita con el prefijo que publica la fuente, nunca con uno
        fabricado, porque ese prefijo es el único dato que la bandera
        lee."""
        _insertar_entidad(conn, nif="U02560001", nombre_preferido="UNA UTE REAL")
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT forma_juridica, es_ute FROM entidad")
            assert cur.fetchone() == ("U", True)

    def test_sin_nif_no_se_inventa_ni_forma_juridica_ni_bandera(self, conn):
        """NULL y no `false`. `false` afirmaría "esta entidad no es una
        UTE" sin evidencia, y hay contraejemplo medido:
        `U800349X FUNDACIÓ RAMON LLULL` está en el cubo sin NIF -- empieza
        por `U` pero tiene seis dígitos, así que no se extrae -- y con
        `false` por defecto diría que no es UTE sin que nadie lo haya
        mirado."""
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT forma_juridica, es_ute FROM entidad")
            assert cur.fetchone() == (None, None)


@pytest.mark.db
class TestEntidadNifEsUnaFormaPublicada:
    """`entidad_nif_es_una_forma_publicada`: "nunca se fabrica un NIF",
    subido de promesa a restricción. Los tres patrones son literalmente los
    de `boe_agent.dominio.nif` (ver
    `tests/dominio/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo`, que
    los compara como texto contra este mismo fichero)."""

    @pytest.mark.parametrize(
        "nif,por_que",
        [
            ("SIN-NIF-31", "un cubo sintético: la fabricación que O2 prohíbe"),
            ("I20001568", "registro consular: `I` no está en el patrón de CIF"),
            ("FR381624139", "IVA francés, medido en el cubo sin NIF"),
            ("J-07517430-5", "NIF español con guiones, medido en el cubo sin NIF"),
            ("U800349X", "seis dígitos, no siete: medido en el cubo sin NIF"),
            ("", "la cadena vacía no es ninguna de las tres formas"),
            ("q2866001g", "en minúsculas: `extraer_nif` siempre devuelve mayúsculas"),
        ],
    )
    def test_lo_que_la_fuente_no_publico_como_nif_no_entra(self, conn, nif, por_que):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nif=nif)
        assert (
            excinfo.value.diag.constraint_name == "entidad_nif_es_una_forma_publicada"
        ), por_que
        conn.rollback()

    @pytest.mark.parametrize(
        "nif", ["Q2866001G", "J44511038", "U02560001", "B96863766"]
    )
    def test_un_cif_publicado_entra(self, conn, nif):
        _insertar_entidad(conn, nif=nif)
        conn.commit()
        assert _contar_entidades(conn) == 1

    @pytest.mark.parametrize("nif", ["12345678Z", "X1234567L"])
    def test_un_dni_o_un_nie_tambien_entran_y_eso_es_deliberado(self, conn, nif):
        """La decisión O1.3 del propietario, en el esquema: un NIF con forma
        de persona física **no se rechaza**. La regla "ninguna persona
        física" se escribió creyendo que la máscara de BDNS las capturaba a
        todas, y está medido que no -- 29 de las 198 organizaciones sin NIF
        son personas físicas que BDNS publica con nombre y SIN máscara, y
        `05-scope-rules.md` manda espejar la decisión de divulgación de la
        fuente. Un CHECK aquí abortaría la ventana entera; la conducta
        correcta es contarlas y publicar la cifra, que es trabajo de la
        proyección.

        Medido: 0 DNI y 0 NIE sobre las 29.215 organizaciones con NIF
        -- *no he encontrado ninguno*, que no es *no existe ninguno*."""
        _insertar_entidad(conn, nif=nif, nombre_preferido="PERSONA PUBLICADA")
        conn.commit()
        assert _contar_entidades(conn) == 1

    def test_el_nif_de_una_entidad_sin_nif_es_null_y_se_acepta(self, conn):
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        assert _contar_entidades(conn) == 1


@pytest.mark.db
class TestEntidadIdPersonaPositivo:
    """`entidad_id_persona_positivo`: la otra mitad de "nunca se fabrica
    una clave". Un centinela en `id_persona` -- un `0`, un `-1` -- fundiría
    bajo una sola fila (`idp:0`) a todas las entidades cuyo `idPersona` no
    se supiera, que es exactamente lo que la decisión O2 se propuso evitar.
    Medido: sobre las 291 organizaciones del fixture `idPersona` va de
    5.543.201 a 22.286.265 y no falta en ninguna."""

    @pytest.mark.parametrize("id_persona", [0, -1])
    def test_un_centinela_no_es_un_id_persona(self, conn, id_persona):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nif=None, id_persona=id_persona)
        assert excinfo.value.diag.constraint_name == "entidad_id_persona_positivo"
        conn.rollback()

    def test_id_persona_null_se_acepta(self, conn):
        """Nullable porque BOE no publica `idPersona`: una entidad vista
        sólo como órgano o adjudicatario de un anuncio tendrá NIF y no
        tendrá esto."""
        _insertar_entidad(conn, id_persona=None)
        conn.commit()
        assert _contar_entidades(conn) == 1


@pytest.mark.db
class TestEntidadIdPersonaUnico:
    """`entidad_id_persona_unico`: el 1:1 medido entre NIF e `idPersona`
    (0 violaciones en los dos sentidos sobre 23.922 NIF distintos),
    convertido en propiedad del esquema en vez de en un test aparte que
    alguien tiene que acordarse de correr. La dirección "un NIF no está en
    dos filas" ya la da la PRIMARY KEY sobre `clave`; ésta da la
    contraria."""

    def test_dos_entidades_no_pueden_compartir_id_persona(self, conn):
        _insertar_entidad(conn, nif="Q2866001G", id_persona=5543201)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_entidad(
                conn, nif="J44511038", id_persona=5543201, nombre_preferido="OTRA"
            )
        assert excinfo.value.diag.constraint_name == "entidad_id_persona_unico"
        conn.rollback()
        assert _contar_entidades(conn) == 1

    def test_varias_entidades_sin_id_persona_conviven(self, conn):
        """Una UNIQUE sobre una columna nullable admite tantos NULL como
        haga falta: las entidades de BOE no estorban entre sí."""
        _insertar_entidad(conn, nif="Q2866001G", id_persona=None)
        _insertar_entidad(
            conn, nif="J44511038", id_persona=None, nombre_preferido="OTRA"
        )
        conn.commit()
        assert _contar_entidades(conn) == 2


@pytest.mark.db
class TestEntidadNombrePreferido:
    """`entidad_nombre_preferido_no_vacio` y
    `entidad_nombre_preferido_no_enmascarado`. La segunda es la
    restricción del propietario duplicada a propósito respecto a
    `concesion_beneficiario_no_enmascarado` (`0007`): el valor de un espejo
    está justamente en no fiarse de la clasificación que trae el
    llamante."""

    def test_un_nombre_vacio_no_es_un_nombre(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nombre_preferido="")
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_preferido_no_vacio"
        )
        conn.rollback()

    def test_nombre_preferido_null_se_rechaza(self, conn):
        """NOT NULL: toda entidad nace de al menos un registro observado, y
        ese registro trae `beneficiario`. Una entidad sin ningún nombre
        sería un fallo de la proyección, no una fila legítima."""
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insertar_entidad(conn, nombre_preferido=None)
        assert excinfo.value.diag.column_name == "nombre_preferido"
        conn.rollback()

    def test_una_persona_fisica_enmascarada_no_llega_a_la_tabla_de_nombres(self, conn):
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nombre_preferido="***7919** PERSONA SINTETICA 001")
        assert (
            excinfo.value.diag.constraint_name
            == "entidad_nombre_preferido_no_enmascarado"
        )
        conn.rollback()

    def test_un_asterisco_en_cualquier_posicion_tambien_se_rechaza(self, conn):
        """El patrón es `'%*%'`, no `'*%'`, por el mismo motivo medido que
        en `0007`: los 309 beneficiarios enmascarados del día del fixture
        contienen `*` y ninguno de los 291 nombres de organización lo
        contiene en ninguna posición, así que la red ancha es
        estrictamente más fuerte -- sobre ESA población de un solo día.

        Corrección 2026-09-14: "no cuesta ni un falso rechazo" era la
        frase de aquí hasta esta fecha, y es falsa fuera de esa
        población -- está medido que lo es (dos sondas en vivo,
        2026-09-14: 47 de 149.057 en `grandesbeneficiarios` y 154 de
        154.588 `beneficiario` en cuatro días más fixtures, ambas con
        NIF societario válido y el asterisco fuera del primer token; la
        hipótesis de truncamiento a 40 caracteres es falsa, 0 de 47; y
        15 de 134.327 personas físicas enmascaradas llevan la misma
        forma de asterisco suelto al final, así que la posición sola no
        distingue). Desglose completo en el comentario de
        `concesion_beneficiario_no_enmascarado`,
        `migraciones/0007_l1_concesiones.sql`. La CHECK se queda ancha
        mientras **D6-9** (`PROGRESS.md` §14b) -- del propietario --
        siga abierta."""
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, nombre_preferido="ASOCIACION ESTRELLA * DEL MAR")
        assert (
            excinfo.value.diag.constraint_name
            == "entidad_nombre_preferido_no_enmascarado"
        )
        conn.rollback()


# --- `entidad_nombre` --------------------------------------------------------

#: Una grafía válida. `entidad_clave` se rellena en cada test con la clave
#: real de la entidad que se acaba de insertar: es una FK y no hay manera
#: de escribirla a mano sin saber qué produjo la columna generada.
#: Una grafía válida, DISTINTA de la que `_insertar_entidad` escribe sola
#: (`nombre_preferido`), para que insertarla no choque con aquélla: es la
#: forma catalana del mismo nombre, una de las 133 grafías medidas de
#: `Q2866001G`.
ENTIDAD_NOMBRE_VALIDO = {
    "nombre_raw": "CREU ROJA ESPANYOLA",
    "fuente": "bdns",
    "veces": 4,
}


def _insertar_entidad_nombre(conn, **overrides) -> None:
    fila = {**ENTIDAD_NOMBRE_VALIDO, **overrides}
    columnas = list(fila.keys())
    placeholders = ", ".join(f"%({c})s" for c in columnas)
    conn.execute(
        f"INSERT INTO entidad_nombre ({', '.join(columnas)}) VALUES ({placeholders})",
        fila,
    )


def _contar_nombres(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM entidad_nombre")
        (n,) = cur.fetchone()
    return n


@pytest.fixture
def conn_con_entidad(conn):
    """`conn` con una entidad ya escrita y confirmada, más su clave: casi
    todos los tests de `entidad_nombre` necesitan un destino real para la
    FK antes de poder probar cualquier otra cosa."""
    _insertar_entidad(conn)
    conn.commit()
    return conn, _clave_de(conn, "CRUZ ROJA ESPANOLA")


@pytest.mark.db
class TestEntidadNombreApuntaAUnaEntidad:
    """`entidad_nombre_entidad_fk`. Es la FK que aquí **sí** es
    declarable, al revés que la de `concesion.nif_beneficiario` -- y la
    diferencia no es de fuerza, es de dirección: aquí la dependencia va de
    lo derivado a lo derivado, dentro del mismo paso de proyección."""

    def test_una_grafia_sin_entidad_se_rechaza(self, conn):
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave="nif:Q2866001G")
        assert excinfo.value.diag.constraint_name == "entidad_nombre_entidad_fk"
        conn.rollback()

    def test_una_grafia_con_su_entidad_se_acepta(self, conn_con_entidad):
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(conn, entidad_clave=clave)
        conn.commit()
        # 2: la preferida, que `_insertar_entidad` escribe sola, y ésta.
        assert _contar_nombres(conn) == 2

    def test_tambien_apunta_a_una_entidad_sin_nif(self, conn):
        """La FK va contra `clave`, no contra `nif` -- que es toda la razón
        por la que `03-entidades.md` ya no se puede seguir al pie de la
        letra: una entidad sin NIF no tendría por dónde ser
        referenciada."""
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        _insertar_entidad_nombre(
            conn, entidad_clave="idp:6276670", nombre_raw="RYANAIR LIMITED"
        )
        conn.commit()
        assert _contar_nombres(conn) == 2


@pytest.mark.db
class TestEntidadNombreFuenteValida:
    """`entidad_nombre_fuente_valida`: conjunto cerrado de dos valores,
    mismo patrón que `cuarentena_invariante_valido` en `0007`. Dos porque
    hay dos libros y no se cruzan nunca."""

    @pytest.mark.parametrize("fuente", ["bdns", "boe"])
    def test_los_dos_libros_se_aceptan(self, conn_con_entidad, fuente):
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(conn, entidad_clave=clave, fuente=fuente)
        conn.commit()
        assert _contar_nombres(conn) == 2

    @pytest.mark.parametrize("fuente", ["BDNS", "", "bdns ", "otra"])
    def test_cualquier_otra_cosa_se_rechaza(self, conn_con_entidad, fuente):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, fuente=fuente)
        assert excinfo.value.diag.constraint_name == "entidad_nombre_fuente_valida"
        conn.rollback()

    def test_el_conjunto_cerrado_es_exactamente_esos_dos(self, conn):
        """Le pregunta a la base, no a una lista escrita a mano: el mismo
        recurso que `test_l1_esquema.py::
        test_invariante_valido_acepta_exactamente_los_valores_del_conjunto_cerrado`."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'entidad_nombre_fuente_valida'"
            )
            (definicion,) = cur.fetchone()
        assert "'bdns'" in definicion and "'boe'" in definicion
        assert definicion.count("'") == 4, definicion


@pytest.mark.db
class TestEntidadNombreRawNoVacioNiEnmascarado:
    """`entidad_nombre_raw_no_vacio` y `entidad_nombre_raw_no_enmascarado`.
    La segunda es el espejo de la de `entidad`, sobre la superficie más
    ancha de la unidad: aquí van **todas** las grafías observadas, no sólo
    la preferida."""

    def test_una_grafia_vacia_no_es_una_grafia(self, conn_con_entidad):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, nombre_raw="")
        assert excinfo.value.diag.constraint_name == "entidad_nombre_raw_no_vacio"
        conn.rollback()

    def test_nombre_raw_null_se_rechaza(self, conn_con_entidad):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, nombre_raw=None)
        assert excinfo.value.diag.column_name == "nombre_raw"
        conn.rollback()

    @pytest.mark.parametrize(
        "nombre_raw",
        [
            "***7919** PERSONA SINTETICA 001",
            "  ***7919** PERSONA SINTETICA 001",
            "ASOCIACION ESTRELLA * DEL MAR",
            "TERMINA EN ASTERISCO *",
        ],
    )
    def test_ninguna_grafia_enmascarada_llega(self, conn_con_entidad, nombre_raw):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad_nombre(
                conn, entidad_clave=clave, nombre_raw=nombre_raw
            )
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_raw_no_enmascarado"
        )
        conn.rollback()

    def test_el_mojibake_si_pasa_y_tiene_que_pasar(self, conn_con_entidad):
        """`ESPAÃ‘OLA` es una de las cinco familias de mojibake medidas en
        las 133 grafías de `Q2866001G`. Store what the source said: esta
        tabla existe para conservar exactamente esa evidencia, así que
        ninguna guarda puede confundir "corrupto" con "prohibido"."""
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(
            conn, entidad_clave=clave, nombre_raw="CRUZ ROJA ESPAÃ‘OLA"
        )
        conn.commit()
        assert _contar_nombres(conn) == 2


@pytest.mark.db
class TestEntidadNombreVeces:
    """`entidad_nombre_veces_no_negativo`. **Cero es legítimo y portante**:
    es el valor de una grafía retenida cuya única fila de `concesion` fue
    superseded. Exigir `> 0` habría hecho imposible de escribir
    precisamente la fila que esta tabla existe para conservar."""

    def test_una_grafia_retenida_sin_filas_vigentes_sigue_estando(
        self, conn_con_entidad
    ):
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(conn, entidad_clave=clave, veces=0)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT veces FROM entidad_nombre WHERE nombre_raw = %s",
                (ENTIDAD_NOMBRE_VALIDO["nombre_raw"],),
            )
            assert cur.fetchone() == (0,)

    def test_un_recuento_negativo_no_cuenta_nada(self, conn_con_entidad):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, veces=-1)
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_veces_no_negativo"
        )
        conn.rollback()

    def test_veces_null_se_rechaza(self, conn_con_entidad):
        """Sin DEFAULT y NOT NULL: quien proyecta tiene que decir el
        número, no heredarlo."""
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, veces=None)
        assert excinfo.value.diag.column_name == "veces"
        conn.rollback()


@pytest.mark.db
class TestEntidadNombreGrano:
    """`entidad_nombre_grano`: una grafía, de una fuente, para una entidad,
    aparece una sola vez. Reproyectar no puede duplicarla -- `veces` es el
    sitio donde va el recuento, no un número de filas."""

    def test_la_misma_grafia_de_la_misma_fuente_no_se_duplica(self, conn_con_entidad):
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(conn, entidad_clave=clave)
        conn.commit()
        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, veces=99)
        assert excinfo.value.diag.constraint_name == "entidad_nombre_grano"
        conn.rollback()
        assert _contar_nombres(conn) == 2

    def test_la_misma_grafia_de_otra_fuente_es_otra_observacion(
        self, conn_con_entidad
    ):
        """`fuente` está dentro del grano a propósito: la misma cadena
        vista en BDNS y en BOE son dos observaciones distintas, y fundirlas
        perdería de qué libro salió cada una."""
        conn, clave = conn_con_entidad
        _insertar_entidad_nombre(conn, entidad_clave=clave, fuente="bdns")
        _insertar_entidad_nombre(conn, entidad_clave=clave, fuente="boe")
        conn.commit()
        assert _contar_nombres(conn) == 3

    def test_dos_grafias_distintas_de_la_misma_entidad_conviven(
        self, conn_con_entidad
    ):
        """El caso de `Q2866001G`, que es el criterio de aceptación de la
        unidad: 133 grafías en el histórico completo bajo un solo
        `idPersona`, en cuatro idiomas. Ninguna se pierde y todas apuntan a
        la misma entidad."""
        conn, clave = conn_con_entidad
        for grafia in (
            "CREU ROJA ESPANYOLA",
            "GURUTZE GORRIA",
            "CRUZ ROJA ESPAÃ‘OLA",
        ):
            _insertar_entidad_nombre(conn, entidad_clave=clave, nombre_raw=grafia)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*), count(DISTINCT entidad_clave) FROM entidad_nombre"
            )
            assert cur.fetchone() == (4, 1)


# --- completitud -------------------------------------------------------------


@pytest.mark.db
class TestCompletitudRestriccionesEntidades:
    """La red que hace que estas dos tablas no sean invisibles, con la
    **misma forma triple** que `test_l1_esquema.py` tuvo que alcanzar tras
    tres rondas de arreglo -- y que se replica aquí entera a propósito,
    porque el test existente sólo cubre `concesion` y `cuarentena` **por
    nombre** (`test_l1_esquema.py:1004,1036`): no hay ningún bucle genérico
    sobre "todas las tablas del esquema", así que una tabla nueva no hereda
    ninguna red.

    Es el defecto #13 de este proyecto, y merece repetirse porque es la
    razón de que esta clase exista: aquel test decía cubrir "ninguna
    restricción se queda sin probar" **filtrando por `contype = 'c'`**, así
    que UNIQUE, FOREIGN KEY, PRIMARY KEY, los índices sueltos y NOT NULL se
    le escapaban -- cuatro de los cinco tipos que decía cubrir. Las tres
    consultas de abajo son las tres que hicieron falta para taparlo:

    1. `pg_constraint` con los **cinco** `contype`, no sólo `c`;
    2. `pg_index`/`pg_class`, porque un `CREATE UNIQUE INDEX` suelto no es
       una restricción de tabla y no aparece en `pg_constraint`;
    3. `pg_attribute.attnotnull`, porque NOT NULL no vive en ninguna de las
       dos anteriores."""

    _TIPOS = ["c", "u", "f", "p", "x"]

    def _restricciones_e_indices_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = to_regclass(%s) AND contype = ANY(%s)",
                (tabla, self._TIPOS),
            )
            restricciones = {fila[0] for fila in cur.fetchall()}
            cur.execute(
                "SELECT c.relname FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass(%s)",
                (tabla,),
            )
            indices = {fila[0] for fila in cur.fetchall()}
        return restricciones | indices

    def _columnas_not_null_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = to_regclass(%s) AND attnum > 0 "
                "AND NOT attisdropped AND attnotnull",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    def test_entidad_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        assert self._restricciones_e_indices_de(conn, "entidad") == {
            "entidad_pkey",
            "entidad_id_persona_unico",
            "entidad_nif_es_una_forma_publicada",
            "entidad_id_persona_positivo",
            "entidad_nombre_preferido_no_vacio",
            "entidad_nombre_preferido_no_enmascarado",
            # Ronda de arreglo 1 (M6): la FOREIGN KEY diferida que ata
            # `nombre_preferido` a una grafía realmente observada. No crea
            # índice sobre `entidad` -- PostgreSQL no indexa el lado que
            # referencia --, así que sólo aparece por `pg_constraint`.
            "entidad_nombre_preferido_observado",
        }
        # Sin índice suelto: los dos que hay (`entidad_pkey` y
        # `entidad_id_persona_unico`) los crea una restricción de tabla, así
        # que ya salen de `pg_constraint` y la unión no añade nada. Y sin
        # `UNIQUE (nif)`, que sería exactamente redundante con la PK porque
        # `'nif:' || nif` es inyectiva -- ver el comentario (2) de la
        # migración.

    def test_entidad_nombre_tiene_exactamente_las_restricciones_e_indices_esperados(
        self, conn
    ):
        assert self._restricciones_e_indices_de(conn, "entidad_nombre") == {
            "entidad_nombre_pkey",
            "entidad_nombre_grano",
            "entidad_nombre_entidad_fk",
            "entidad_nombre_fuente_valida",
            "entidad_nombre_raw_no_vacio",
            "entidad_nombre_raw_no_enmascarado",
            "entidad_nombre_veces_no_negativo",
        }
        # Sin índice suelto sobre `entidad_clave`: es la primera columna del
        # índice único que crea `entidad_nombre_grano`, así que el acceso
        # "dame las grafías de esta entidad" ya está servido. Se comprueba
        # aquí porque un índice de más es tan invisible como uno de menos.

    def test_entidad_tiene_exactamente_las_columnas_not_null_esperadas(self, conn):
        assert self._columnas_not_null_de(conn, "entidad") == {
            "clave",
            "nombre_preferido",
            "nombre_preferido_fuente",
            "proyectada_en",
        }
        # Las 4 nullable a propósito: `nif` e `id_persona` porque cada
        # procedencia tiene una de las dos, y `forma_juridica`/`es_ute`
        # porque no se inventan cuando no hay NIF. 4 + 4 = las 8 columnas
        # de la tabla. El conjunto exacto de columnas lo ata
        # `TestFormaDeLasColumnas`, que además ve el tipo y el DEFAULT.

    def test_entidad_nombre_tiene_exactamente_las_columnas_not_null_esperadas(
        self, conn
    ):
        assert self._columnas_not_null_de(conn, "entidad_nombre") == {
            "id",
            "entidad_clave",
            "nombre_raw",
            "fuente",
            "veces",
        }
        # Las 5 columnas de la tabla, ninguna nullable: una grafía sin
        # entidad, sin texto, sin libro o sin recuento no es una
        # observación.


# --- Ronda de arreglo 1: los tests escritos DESDE LA PROPIEDAD ---------------
#
# La revisión midió el coste del TDD invertido de la primera ronda y el
# diagnóstico fue nítido: donde el brief dictó la prueba, la prueba
# constriñe; donde la prueba salió de leer el esquema ya escrito, describe.
# Las cuatro clases de abajo (y las dos de `entidad_nombre` que las siguen)
# se escribieron ANTES de tocar el esquema, enunciando la propiedad y no
# mirando lo que la migración ya decía.


def _acepta_nif(conn, valor: str) -> bool:
    """¿Acepta la base este valor en `entidad.nif`? Un savepoint por
    intento, para poder preguntar muchas veces en la misma transacción."""
    with conn.transaction(force_rollback=True):
        try:
            _insertar_entidad(conn, nif=valor, id_persona=None)
        except psycopg.errors.CheckViolation:
            return False
    return True


#: Cadenas que la fuente SÍ publicó como NIF, o que tienen exactamente la
#: forma de una de las tres que `extraer_nif` produce.
_NIF_QUE_LA_FUENTE_PUBLICA = [
    "Q2866001G",    # Cruz Roja
    "J44511038",    # la del fixture
    "U02560001",    # la UTE de 180 concesiones
    "B96863766",    # el beneficiario más largo del fixture
    "12345678Z",    # DNI: O1 manda conservarlo
    "X1234567L",    # NIE: idem
]

#: Cadenas que NO son un NIF publicado. Cada una responde a un modo de
#: fallo nombrado, no a "se me ocurrió una cadena rara".
_NO_SON_NIF_PUBLICADO = [
    "SIN-NIF-31",       # cubo sintético: la fabricación que O2 prohíbe
    "BDNS:6276670",     # clave fabricada con el id interno de la fuente
    "idp:6276670",      # invasión del otro espacio de clave
    "nif:Q2866001G",    # la clave, metida en la columna de la que sale
    "I20001568",        # registro consular medido
    "FR381624139",      # IVA francés medido
    "J-07517430-5",     # NIF con guiones, medido
    "U800349X",         # NRT andorrano medido: 6 dígitos, no 7
    "60/142/01058",     # número fiscal alemán medido
    "000001045470",     # identificador extranjero numérico medido
    "",                 # vacío
    "   ",              # sólo espacios
    "Q286001G",         # un dígito de menos
    "Q28660011G",       # un dígito de más
    "q2866001g",        # minúsculas
    " Q2866001G",       # espacio delante
    "Q2866001G ",       # espacio detrás
    "O2866001G",        # la O no está en la clase de CIF
    "I2866001G",        # la I tampoco
    "T2866001G",        # la T tampoco
    "Q2866001Z",        # carácter de control fuera de [0-9A-J]
    # Integración, I-2/I-7: el valor que estaba aquí excluido porque el
    # oráculo y la base discrepaban sobre él. `boe_agent.dominio.nif` terminaba
    # sus tres patrones en `$` -- que en Python empareja antes de un
    # salto de línea final y en POSIX no --, así que el módulo lo
    # aceptaba y esta CHECK lo rechazaba. Con `\Z` en los dos lados ya no
    # discrepan, así que vuelve al corpus de rechazos y
    # `test_el_unico_punto_en_que_la_base_y_el_oraculo_discrepan` se
    # retira, que es lo que su propio mensaje de fallo pedía.
    "Q2866001G\n",      # salto de línea final
]


@pytest.mark.db
class TestEntidadNifAceptaExactamenteLoQueLaFuentePublica:
    """**Propiedad, no forma.** La ronda anterior probaba cómo está
    ESCRITA la CHECK (tres alternativas con forma de regex) en vez de qué
    ACEPTA. La revisión lo midió: añadir una cuarta alternativa que no sea
    un regex -- `OR nif LIKE 'BDNS:%'` -- dejaba la suite entera en 997
    verdes y metía `nif = 'BDNS:6276670'` en la tabla, que es literalmente
    uno de los dos ejemplos que la propia migración nombra como
    prohibidos.

    El enunciado correcto no habla de alternativas ni de regex: **la base
    acepta un valor en `entidad.nif` si y sólo si `boe_agent.dominio.nif` lo
    reconoce como una de las tres formas publicadas.** `boe_agent.dominio.nif` es
    el oráculo -- la única definición de NIF del proyecto -- y la base
    tiene que coincidir con él sobre cualquier cadena, no sobre siete
    elegidas a mano."""

    @pytest.mark.parametrize("valor", _NIF_QUE_LA_FUENTE_PUBLICA)
    def test_lo_que_el_oraculo_reconoce_la_base_lo_acepta(self, conn, valor):
        assert _es_forma_publicada(valor), "el corpus dice que esto es un NIF"
        assert _acepta_nif(conn, valor)

    @pytest.mark.parametrize("valor", _NO_SON_NIF_PUBLICADO)
    def test_lo_que_el_oraculo_no_reconoce_la_base_lo_rechaza(self, conn, valor):
        assert not _es_forma_publicada(valor), "el corpus dice que esto NO lo es"
        assert not _acepta_nif(conn, valor)

    # Integración, I-2/I-7: aquí vivía
    # `test_el_unico_punto_en_que_la_base_y_el_oraculo_discrepan`, escrito
    # para retirarse solo el día que alguien arreglara `boe_agent.dominio.nif`.
    # Ese día llegó: los tres patrones del módulo terminan en `\Z` y los
    # tres literales de `entidad_nif_es_una_forma_publicada` con ellos, en
    # el mismo commit. Ya no hay ningún punto de discrepancia, así que el
    # test se retira **y el valor vuelve al corpus** -- que es la mitad
    # que de verdad importa: retirarlo sin devolver `'Q2866001G\n'` a
    # `_NO_SON_NIF_PUBLICADO` habría dejado el caso sin vigilar en
    # silencio, que es el defecto de la casa con cara de limpieza.
    # `test_lo_que_el_oraculo_no_reconoce_la_base_lo_rechaza` lo cubre
    # ahora, por el camino normal y sin excepción.

    def test_la_base_y_el_oraculo_coinciden_sobre_todas_las_letras_iniciales(
        self, conn
    ):
        """Barrido sobre las 26 letras y los 10 dígitos como primer
        carácter, con el resto de la cadena fijo y válido. No hay lista
        escrita a mano que envejecer: se compara contra el oráculo, letra
        a letra."""
        discrepancias = []
        for inicial in _ALFABETO_Y_DIGITOS:
            candidato = f"{inicial}2866001G"
            if _acepta_nif(conn, candidato) != _es_forma_publicada(candidato):
                discrepancias.append(candidato)
        assert discrepancias == []


@pytest.mark.db
class TestEsUteEsVerdadSoloParaLaU:
    """**Propiedad, no tres puntos.** La ronda anterior fijaba
    `U02560001 -> true`, `Q2866001G -> false` y `NULL -> NULL`, y nada
    más. La revisión lo midió: ensanchar la expresión a
    `left(nif,1) IN ('U','V')` dejaba la suite en 997 verdes, y habría
    publicado como UTE **475 de las 29.215 organizaciones con NIF** del
    barrido (1,63 %) y **29 de las 291 del fixture** (9,97 %) -- los `V`,
    que el propio apartado (3)(a) de la migración explica que son A.I.E.

    El enunciado correcto es universal: sobre un NIF de forma publicada,
    `es_ute` es verdad **si y sólo si** su letra inicial es `U`. Una sola
    letra de las veinte, y las diecinueve restantes son el caso negativo
    que faltaba."""

    def test_exactamente_una_letra_inicial_levanta_la_bandera(self, conn):
        levantan = []
        for inicial in _ALFABETO_Y_DIGITOS:
            candidato = f"{inicial}2866001G"
            if not _es_forma_publicada(candidato):
                continue
            _insertar_entidad(
                conn, nif=candidato, id_persona=None, nombre_preferido=f"E{inicial}"
            )
            with conn.cursor() as cur:
                cur.execute("SELECT es_ute FROM entidad WHERE nif = %s", (candidato,))
                (bandera,) = cur.fetchone()
            if bandera:
                levantan.append(inicial)
        conn.commit()
        assert levantan == ["U"]

    def test_sin_nif_la_bandera_no_se_inventa(self, conn):
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT es_ute FROM entidad WHERE nif IS NULL")
            assert cur.fetchone() == (None,)


@pytest.mark.db
class TestUnaEntidadPuedeAdquirirUnNifSinPerderSusGrafias:
    """**La propiedad que faltaba entera**: la ronda anterior no ejecutó
    ni un solo `UPDATE`, porque la migración no hablaba de `UPDATE`.

    Una entidad del cubo sin NIF **puede adquirir un NIF**, y por tres
    caminos que no tienen nada de exótico: (a) BDNS empieza a publicar el
    NIF de un beneficiario que antes no lo traía; (b) nuestra propia
    extracción mejora -- hay tres registros medidos con NIF español y
    guiones (`J-07517430-5`, `J08520905-0`, `J-08520905-0`) que hoy no
    extraen y extraerían el día que alguien normalice el guion; (c) el
    mismo `idPersona` aparece con prefijo de NIF en unos registros y sin
    él en otros.

    Cuando eso pasa, la clave de la entidad cambia (`idp:N -> nif:X`), y
    lo que NO puede pasar es que la entidad pierda sus grafías: la tabla
    existe precisamente para no perder ninguna."""

    def test_al_adquirir_un_nif_las_grafias_siguen_a_la_entidad(self, conn):
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        _insertar_entidad_nombre(
            conn, entidad_clave="idp:6276670", nombre_raw="RYANAIR LIMITED", veces=3
        )
        conn.commit()

        conn.execute(
            "UPDATE entidad SET nif = %s WHERE id_persona = %s", ("A28015865", 6276670)
        )
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT clave, forma_juridica, es_ute FROM entidad")
            assert cur.fetchall() == [("nif:A28015865", "A", False)]
            cur.execute(
                "SELECT entidad_clave, nombre_raw FROM entidad_nombre "
                "ORDER BY nombre_raw"
            )
            assert cur.fetchall() == [
                ("nif:A28015865", "RYANAIR LIMITED"),
                ("nif:A28015865", "RYANAIR LTD"),
            ]

    def test_insertarla_otra_vez_con_nif_no_crea_una_segunda_entidad(self, conn):
        """El otro camino, el que toma un upsert ingenuo: volver a
        insertar la misma entidad, ahora con NIF. La clave generada es
        distinta, así que la PRIMARY KEY no la ve -- tiene que ser
        `entidad_id_persona_unico` quien diga "ésta ya está, promuévela"."""
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as excinfo:
            _insertar_entidad(
                conn,
                nif="A28015865",
                id_persona=6276670,
                nombre_preferido="RYANAIR LTD",
            )
        assert excinfo.value.diag.constraint_name == "entidad_id_persona_unico"
        conn.rollback()
        assert _contar_entidades(conn) == 1


@pytest.mark.db
class TestNombrePreferidoEsUnaGrafiaObservada:
    """**La mitad APLICABLE de la decisión 2.** La ronda anterior concluyó
    que el esquema no puede imponer "se elige por frecuencia sobre cadenas
    exactas" -- cierto -- y se detuvo ahí. La revisión señala la mitad que
    sí es expresable y no se expresó: **`nombre_preferido` tiene que ser
    una de las grafías observadas de esa entidad**.

    Sin esa atadura, una proyección que normalizara agresivamente, quitara
    acentos o eligiera por parecido -- los cuatro caminos que
    `_constraints.md` 2 nombra como prohibidos -- escribiría ahí una
    cadena que la fuente nunca publicó, y ni el esquema ni ningún test se
    enterarían. Es la superficie donde esta unidad es *más fácil de violar
    por comodidad*."""

    def test_un_nombre_jamas_observado_no_puede_ser_el_preferido(self, conn):
        _insertar_entidad(
            conn, con_grafia=False, nombre_preferido="Cruz Roja (normalizado)"
        )
        _insertar_entidad_nombre(
            conn, entidad_clave="nif:Q2866001G", nombre_raw="CRUZ ROJA ESPANOLA"
        )
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            conn.commit()
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_preferido_observado"
        )
        conn.rollback()

    def test_una_entidad_sin_ninguna_grafia_no_se_sostiene(self, conn):
        """El `NOT NULL` de `nombre_preferido` se justifica con "toda
        entidad nace de al menos un registro observado". Si eso es verdad,
        una entidad sin ninguna fila en `entidad_nombre` no debería poder
        existir."""
        _insertar_entidad(conn, con_grafia=False)
        with pytest.raises(psycopg.errors.ForeignKeyViolation) as excinfo:
            conn.commit()
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_preferido_observado"
        )
        conn.rollback()

    def test_con_su_grafia_observada_se_acepta(self, conn):
        _insertar_entidad(conn, con_grafia=False)
        _insertar_entidad_nombre(
            conn, entidad_clave="nif:Q2866001G", nombre_raw="CRUZ ROJA ESPANOLA"
        )
        conn.commit()
        assert _contar_entidades(conn) == 1


@pytest.mark.db
class TestUnNombreDeSoloEspaciosNoEsUnNombre:
    """m1 de la revisión: `<> ''` no rechaza `'   '`. El comentario de la
    guarda dice que existe para que la entidad no se quede *"sin nombre
    que mostrar, que es lo único para lo que existe la columna"* -- y
    `'   '` deja exactamente eso. El argumento entero de la guarda
    duplicada es no fiarse de la clasificación que trae el llamante, así
    que el espejo no puede ser más débil que el original."""

    @pytest.mark.parametrize("blanco", ["   ", "\t", "\n", " \t\n "])
    def test_entidad_nombre_preferido_en_blanco_se_rechaza(self, conn, blanco):
        # `con_grafia=False` a propósito: con la grafía automática, el
        # INSERT de `entidad_nombre` llevaría el mismo blanco y sería
        # `entidad_nombre_raw_no_vacio` quien saltase. El test iría rojo
        # igual bajo mutación, pero por la guarda de la OTRA tabla --
        # encontrado verificando esta misma ronda, y es exactamente el
        # "un rojo no demuestra que el test vigile lo que dice vigilar"
        # de la casa.
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad(conn, con_grafia=False, nombre_preferido=blanco)
        assert (
            excinfo.value.diag.constraint_name == "entidad_nombre_preferido_no_vacio"
        )
        conn.rollback()

    @pytest.mark.parametrize("blanco", ["   ", "\t", "\n", " \t\n "])
    def test_grafia_en_blanco_se_rechaza(self, conn_con_entidad, blanco):
        conn, clave = conn_con_entidad
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            _insertar_entidad_nombre(conn, entidad_clave=clave, nombre_raw=blanco)
        assert excinfo.value.diag.constraint_name == "entidad_nombre_raw_no_vacio"
        conn.rollback()


@pytest.mark.db
class TestFormaDeLasColumnas:
    """**La cuarta red que faltaba** (M7 de la revisión). La red triple de
    `TestCompletitudRestriccionesEntidades` cubre restricciones, índices y
    NOT NULL; no cubre **qué columnas existen**, de qué tipo, con qué
    `DEFAULT` y con qué expresión generada.

    La revisión lo midió añadiendo a `entidad` una séptima columna --
    precisamente `tipo_entidad`, la que el apartado (3)(a) de la migración
    dedica quince líneas a argumentar que NO debe crearse -- y la tanda
    seguía en 121 verdes. El repositorio ya tenía el patrón que faltaba
    (`test_parseo_concesiones.py::TestColumnasDeDominioCoincidenConLaMigracion`
    ata el conjunto de columnas de `concesion`), y estas dos tablas no lo
    heredaban por el mismo motivo por el que no heredaban la red triple:
    no hay ningún bucle genérico sobre las tablas del esquema.

    Se lee del CATÁLOGO y no del `.sql`, que es estrictamente más fuerte:
    no se la puede engañar con un comentario, que es el defecto C1 de la
    ronda anterior.

    **Ronda de arreglo 2 (Menor 2): y ahora sí lee la EXPRESIÓN.** La
    primera versión devolvía sólo los booleanos "¿es generada?" y "¿es
    identidad?", mientras tres docstrings -- éste entre ellos -- decían
    que veía el `DEFAULT`. No lo veía: medido, añadir `DEFAULT 'bdns'` a
    `nombre_preferido_fuente` -- la columna cuyo sentido entero es que
    quien proyecta diga de qué libro salió la grafía -- dejaba la tanda en
    122 verdes. Ahora la tupla lleva el texto de la expresión, así que un
    `DEFAULT` nuevo y un cambio en la expresión de una columna generada se
    ven los dos."""

    #: (nombre, tipo, NOT NULL, ¿identidad?, expresión de DEFAULT/GENERATED)
    def _forma_de(self, conn, tabla: str) -> set[tuple]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT a.attname, format_type(a.atttypid, a.atttypmod), "
                "       a.attnotnull, a.attidentity <> '', "
                "       pg_get_expr(d.adbin, d.adrelid) "
                "FROM pg_attribute a "
                "LEFT JOIN pg_attrdef d "
                "  ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
                "WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 "
                "AND NOT a.attisdropped",
                (tabla,),
            )
            # La expresión se normaliza de espacios: PostgreSQL devuelve el
            # `CASE` maquetado en varias líneas, y comparar contra eso
            # ataría el test a la maquetación del motor en vez de a la
            # expresión.
            return {
                (
                    nombre,
                    tipo,
                    not_null,
                    identidad,
                    None if expr is None else " ".join(expr.split()),
                )
                for nombre, tipo, not_null, identidad, expr in cur.fetchall()
            }

    def test_entidad_tiene_exactamente_estas_columnas(self, conn):
        assert self._forma_de(conn, "entidad") == {
            (
                "clave",
                "text",
                True,
                False,
                "CASE WHEN (nif IS NOT NULL) THEN ('nif:'::text || nif) "
                "ELSE ('idp:'::text || (id_persona)::text) END",
            ),
            ("nif", "text", False, False, None),
            ("id_persona", "bigint", False, False, None),
            (
                "forma_juridica",
                "character(1)",
                False,
                False,
                "CASE WHEN (\"left\"(nif, 1) = ANY (ARRAY['A'::text, 'B'::text, "
                "'C'::text, 'D'::text, 'E'::text, 'F'::text, 'G'::text, "
                "'H'::text, 'J'::text, 'N'::text, 'P'::text, 'Q'::text, "
                "'R'::text, 'S'::text, 'U'::text, 'V'::text, 'W'::text])) "
                "THEN \"left\"(nif, 1) ELSE NULL::text END",
            ),
            ("es_ute", "boolean", False, False, "(\"left\"(nif, 1) = 'U'::text)"),
            ("nombre_preferido", "text", True, False, None),
            ("nombre_preferido_fuente", "text", True, False, None),
            # La única columna de tiempo de la dimensión (revisión de
            # costuras, M-5). No es linaje ni versionado -- ver su
            # comentario en `0008` --: contesta "¿de cuándo es este
            # resumen?", y sin ella un ranking leído de `veces` no se podía
            # datar contra el `concesion` que dice resumir.
            (
                "proyectada_en",
                "timestamp with time zone",
                True,
                False,
                "now()",
            ),
        }

    def test_entidad_nombre_tiene_exactamente_estas_columnas(self, conn):
        assert self._forma_de(conn, "entidad_nombre") == {
            ("id", "bigint", True, True, None),  # GENERATED ... AS IDENTITY
            ("entidad_clave", "text", True, False, None),
            ("nombre_raw", "text", True, False, None),
            ("fuente", "text", True, False, None),
            # `veces` sin DEFAULT, y eso es la mitad de lo que
            # `test_veces_null_se_rechaza` promete: quien proyecta tiene
            # que decir el número, no heredarlo. Hasta esta ronda sólo se
            # comprobaba el NOT NULL.
            ("veces", "integer", True, False, None),
        }

    def test_no_hay_ninguna_tabla_mas_en_el_esquema_de_esta_migracion(self, conn):
        """Una tabla nueva sin red es el defecto #13 un nivel más arriba:
        `TestCompletitudRestriccionesEntidades` y esta clase cubren dos
        tablas **por nombre**, así que una tercera entraría sin que nada
        se enterase. Se pregunta al catálogo por todas las tablas del
        esquema `public` y se compara con la lista completa que las diez
        migraciones crean.

        La unidad 7 lo puso a prueba de verdad: `0009` crea
        `l0_documentos` y este test se puso rojo antes de que ninguna otra
        cosa lo notara. El inventario **no se mantiene solo**, y ése es su
        precio: toda migración que cree una tabla pasa por aquí."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            )
            tablas = {fila[0] for fila in cur.fetchall()}
        assert tablas == {
            "migracion",
            # las ocho taxonomías de `0002`
            "finalidades",
            "instrumentos",
            "beneficiarios",
            "reglamentos",
            "actividades",
            "sectores",
            "regiones",
            "objetivos",
            "l0_paginas",
            # `0009`. Hermana de `l0_paginas` y no una fila suya: una
            # página es un recorte de un universo declarado y lleva
            # `page_size`/`total_elements`; un documento es una cosa
            # entera con identificador propio y no lleva ninguno.
            "l0_documentos",
            "conteos_dia",
            "concesion",
            "cuarentena",
            "entidad",
            "entidad_nombre",
            # `0010`. Hermana de `concesion` y no una fila suya: una
            # subvención tiene un beneficiario y dos importes, un contrato
            # tiene un lote, un adjudicatario por lote y un solo importe que
            # signifique algo.
            "contrato",
            # Hermana de `cuarentena`, anclada a las coordenadas de
            # `l0_documentos`: `pagina` y `page_size` no significan nada aquí.
            "contrato_cuarentena",
            # `0011`. Hermana de `conteos_dia` y **no una fila suya**, aunque
            # aquélla tenga columna `fuente`: sus CHECK codifican la
            # semántica de BDNS y están congeladas, y
            # `conteos_dia_total_elements_positivo` prohíbe el cero. Un día
            # del BOE con edición y sin sección 5A -- 3 de los 27 días de
            # publicación de enero de 2025, el 11% -- es una observación con
            # ÉXITO cuyo conteo es cero, y allí es inescribible salvo
            # declarándola fallida.
            "observaciones_boe",
        }


@pytest.mark.db
class TestDefinicionDeLaCheckDeNif:
    """El complemento de catálogo a
    `TestEntidadNifAceptaExactamenteLoQueLaFuentePublica`: el test de
    arriba comprueba qué acepta la CHECK sobre un corpus; éste comprueba
    que la CHECK **no tiene ninguna alternativa más** que las tres formas,
    sea cual sea su sintaxis.

    Hace falta porque un corpus, por bueno que sea, es finito: la cuarta
    alternativa que la revisión metió (`OR nif LIKE 'BDNS:%'`) se habría
    caído por el corpus, pero otra distinta (`OR length(nif) = 42`) podría
    no estar representada. Se lee `pg_get_constraintdef`, la definición
    normalizada por el propio motor -- inmune a comentarios y a la forma
    exacta en que esté escrita en el `.sql`."""

    def test_la_definicion_tiene_exactamente_cuatro_alternativas(self, conn):
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'entidad_nif_es_una_forma_publicada'"
            )
            (definicion,) = cur.fetchone()
        cuerpo = definicion[definicion.index("(") :].strip().strip("()")
        atomos = {
            trozo.strip().strip("()").replace("::text", "")
            for trozo in cuerpo.split(" OR ")
        }
        assert atomos == {
            "nif IS NULL",
            f"nif ~ '{modulo_nif.CIF.pattern}'",
            f"nif ~ '{modulo_nif.DNI.pattern}'",
            f"nif ~ '{modulo_nif.NIE.pattern}'",
        }, definicion


class TestLasCifrasDelFixtureQueEsteFicheroCongela:
    """m5 de la revisión: `0008` cita en su cabecera cifras que son
    propiedades de `tests/fixtures/concesiones_2026-09-03.json` -- 291
    organizaciones, 309 beneficiarios enmascarados, 600 en total -- y una
    migración no se puede editar una vez aplicada mientras que un fixture
    sí se puede recapturar. Nada ataba las dos cosas: si alguien
    recapturase el día, el comentario congelado quedaría mintiendo y
    ningún test se enteraría.

    Esto lo ata. **Si este test se pone rojo, la decisión no es
    "actualízalo": es mirar `migraciones/0008_entidades.sql` y comprobar
    si sus cifras siguen siendo ciertas** -- y, si ya está aplicada en
    alguna base, que el comentario no se pueda corregir es parte del
    problema que hay que resolver, no un detalle.

    No necesita Postgres: cuenta registros de un JSON."""

    def _registros(self):
        import json
        from pathlib import Path

        ruta_fixture = (
            Path(__file__).resolve().parents[2]
            / "tests"
            / "fixtures"
            / "concesiones_2026-09-03.json"
        )
        return json.loads(ruta_fixture.read_text(encoding="utf-8"))["registros"]

    def test_siguen_siendo_291_organizaciones_y_309_enmascarados(self):
        registros = self._registros()
        enmascarados = [
            r for r in registros if r["beneficiario"].strip().startswith("*")
        ]
        organizaciones = [r for r in registros if r not in enmascarados]
        assert (len(registros), len(organizaciones), len(enmascarados)) == (
            600,
            291,
            309,
        )

    def test_el_id_persona_de_las_organizaciones_sigue_en_el_rango_citado(self):
        """La otra cifra del fichero congelado que se puede verificar:
        `entidad_id_persona_positivo` cita "de 5.543.201 a 22.286.265 y no
        falta en ninguna" sobre esta misma población."""
        organizaciones = [
            r
            for r in self._registros()
            if not r["beneficiario"].strip().startswith("*")
        ]
        ids = [r["idPersona"] for r in organizaciones]
        assert None not in ids
        assert (min(ids), max(ids)) == (5543201, 22286265)


@pytest.mark.db
class TestFormaJuridicaSoloParaPersonasJuridicas:
    """M3 de la revisión, y la parte que le toca al esquema.

    `forma_juridica` se llama forma **jurídica**, y la primera versión
    guardaba ahí `left(nif, 1)` a secas. Eso metía en la columna cosas que
    no son una forma jurídica de nada:

    - `K`, `L` y `M` son marcadores de **persona física** -- Real Decreto
      1065/2007, arts. 19-20: `L` para los españoles residentes en el
      extranjero, `K` para los menores de 14 años, `M` para los
      extranjeros sin NIE. Las tres emparejan el patrón de CIF, porque
      `[A-HJ-NP-SUVW]` incluye el tramo `J-N`.
    - Un DNI daba un **dígito** (`12345678Z` -> `'1'`), y un NIE una letra
      de las suyas (`X`/`Y`/`Z`).

    Las diecisiete que sí son formas jurídicas son las de la Orden
    EHA/451/2008, arts. 2-5. No es una lista curada de las que la decisión
    D2 rechaza -- aquélla es de ENTIDADES, con criterio y mantenimiento --:
    es una tabla publicada en una Orden ministerial.

    **Y no es cosmética.** La decisión O1.3 del propietario manda contar y
    publicar las personas físicas que la fuente publica, y con esta
    expresión `nif IS NOT NULL AND forma_juridica IS NULL` es exactamente
    esa población, computable desde el esquema y **sin depender de ningún
    predicado de Python**.

    *(Integración, I-4: aquí decía que
    `boe_agent.dominio.nif.tiene_forma_de_persona_fisica` "sólo mira DNI y NIE".
    Era cierto al escribirlo y dejó de serlo al fusionarse las ramas -- ese
    predicado reconoce `K`/`L`/`M` desde la ronda de arreglo 1 de la tarea
    1. Y el argumento se sostiene mejor sin él: un `K12345678`, con
    carácter de verificación numérico, sigue sin tener forma de K/L/M para
    el predicado, y esta columna le da NULL igual porque `K` no está entre
    las diecisiete. La población de O1.3 no depende de lo que Python
    reconozca; ése es el punto.)*

    Exposición medida: **0 NIF con prefijo `K`, `L` o `M` sobre las 29.215
    organizaciones con NIF** -- *no he encontrado ninguno*, que no es *no
    existe ninguno*."""

    #: Orden EHA/451/2008, arts. 2-5. **Integración, I-1: se lee del
    #: módulo, no se vuelve a escribir aquí.** Esta clase tenía su propia
    #: copia literal de las diecisiete letras, que era la TERCERA del
    #: proyecto -- Python, SQL y este test --, y dos de las tres ya
    #: discrepaban. La definición vive ahora en
    #: `boe_agent.dominio.nif.LETRAS_DE_PERSONA_JURIDICA`; el texto de la
    #: migración se ata a ella en
    #: `tests/dominio/test_nif.py::TestElPatronDeLaMigracionNoSeMueveSinElCodigo`,
    #: y este test la ata al comportamiento de una Postgres real. Leerla
    #: aquí en vez de copiarla no afloja nada: mover sólo el módulo, o
    #: sólo el esquema, sigue poniendo esto rojo -- lo único que deja de
    #: ser posible es que las dos copias se separen sin que nadie lo vea.
    _LETRAS_DE_PERSONA_JURIDICA = set(modulo_nif.LETRAS_DE_PERSONA_JURIDICA)

    def test_solo_las_diecisiete_letras_de_la_orden_dan_forma_juridica(self, conn):
        con_forma = set()
        for inicial in _ALFABETO_Y_DIGITOS:
            candidato = f"{inicial}2866001G"
            if not _es_forma_publicada(candidato):
                continue
            _insertar_entidad(
                conn, nif=candidato, id_persona=None, nombre_preferido=f"E{inicial}"
            )
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT forma_juridica FROM entidad WHERE nif = %s", (candidato,)
                )
                (forma,) = cur.fetchone()
            if forma is not None:
                assert forma == inicial, "se guarda la letra publicada, sin mapear"
                con_forma.add(inicial)
        conn.commit()
        assert con_forma == self._LETRAS_DE_PERSONA_JURIDICA

    @pytest.mark.parametrize(
        "nif_persona,que_es",
        [
            ("K2866001G", "menor de 14 años (RD 1065/2007 art. 19.2)"),
            ("L2866001G", "español residente en el extranjero (idem)"),
            ("M2866001G", "extranjero sin NIE (art. 20)"),
            ("12345678Z", "DNI: daba el dígito '1' como forma jurídica"),
            ("X1234567L", "NIE"),
        ],
    )
    def test_un_marcador_de_persona_fisica_no_es_una_forma_juridica(
        self, conn, nif_persona, que_es
    ):
        _insertar_entidad(conn, nif=nif_persona, id_persona=None)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT forma_juridica, es_ute FROM entidad")
            assert cur.fetchone() == (None, False), que_es

    def test_la_poblacion_de_o1_3_es_computable_desde_el_esquema(self, conn):
        """Lo que esta decisión compra: la cuota que O1.3 obliga a
        publicar sale de una consulta, sin depender de ningún predicado de
        Python que pueda no ver una familia de letras."""
        _insertar_entidad(conn, nif="Q2866001G", nombre_preferido="ORGANIZACION")
        _insertar_entidad(
            conn, nif="K2866001G", id_persona=None, nombre_preferido="PERSONA CON K"
        )
        _insertar_entidad(
            conn, nif="12345678Z", id_persona=None, nombre_preferido="PERSONA CON DNI"
        )
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT nombre_preferido FROM entidad "
                "WHERE nif IS NOT NULL AND forma_juridica IS NULL "
                "ORDER BY nombre_preferido"
            )
            assert [f[0] for f in cur.fetchall()] == [
                "PERSONA CON DNI",
                "PERSONA CON K",
            ]


# --- Ronda de arreglo 2 ------------------------------------------------------


@pytest.mark.db
class TestNadaReescribeLoQueSeEscribe:
    """**La quinta red** (Mayor 2 de la re-revisión). Las cuatro anteriores
    miran `pg_constraint`, `pg_index`, `pg_attribute.attnotnull` y el
    conjunto de columnas. Ninguna mira lo que puede **reescribir un valor
    de camino a la tabla**.

    Medido por la re-revisión: un `BEFORE INSERT` de once líneas que
    normaliza guiones mete `'J-07517430'` como `nif:J07517430` -- uno de
    los cuatro identificadores que la propia migración nombra como
    prohibidos, y uno de los tres medidos en el cubo sin NIF -- con la
    tanda entera en **122 verdes**. La promesa "nunca se fabrica un NIF"
    estaba atada por tres redes sobre la CHECK y por ninguna sobre la
    tabla.

    Es la forma del defecto #13 otra vez: la red que dice cubrir "todo lo
    que puede cambiar el comportamiento del esquema" no miraba una de las
    cosas que puede cambiarlo. Y un trigger es peor que una columna de más,
    porque una columna sólo existe y un trigger **reescribe**.

    Se cubren las dos formas que PostgreSQL ofrece para eso: triggers y
    reglas (`CREATE RULE`), que son caminos distintos para el mismo
    efecto."""

    def _triggers_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT tgname FROM pg_trigger "
                "WHERE tgrelid = to_regclass(%s) AND NOT tgisinternal",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    def _reglas_de(self, conn, tabla: str) -> set[str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT rulename FROM pg_rewrite "
                "WHERE ev_class = to_regclass(%s) AND rulename <> '_RETURN'",
                (tabla,),
            )
            return {fila[0] for fila in cur.fetchall()}

    @pytest.mark.parametrize("tabla", ["entidad", "entidad_nombre"])
    def test_ningun_trigger_se_interpone(self, conn, tabla):
        assert self._triggers_de(conn, tabla) == set(), (
            "un trigger puede reescribir el valor ANTES de que lo vean las "
            "CHECK: si esta migración necesitara uno, tendría que declararse "
            "aquí y razonarse allí"
        )

    @pytest.mark.parametrize("tabla", ["entidad", "entidad_nombre"])
    def test_ninguna_regla_se_interpone(self, conn, tabla):
        assert self._reglas_de(conn, tabla) == set()

    def test_el_escaner_ve_un_trigger_cuando_lo_hay(self, conn):
        """El canario que le faltaba a esta red (revisión de dientes, m-5).

        Los cuatro tests de arriba afirman un conjunto **vacío**, así que
        pasarían igual con las dos consultas rotas: si `to_regclass`
        devolviera NULL por un nombre mal escrito, o `tgisinternal` se
        leyera al revés, el resultado sería el mismo vacío y nadie se
        enteraría. El espía de SQL de `tests/db/test_entidades.py` lleva su
        canario (`assert ... INSERT != []`) exactamente por esto; esta red
        no lo llevaba.

        Se crea el trigger que la re-revisión midió colándose -- el
        `BEFORE INSERT` que normaliza guiones y mete `'J-07517430'` como
        `nif:J07517430` -- y se exige que el escáner lo vea. Va en una
        transacción que se deshace al terminar el test, y la base es de
        usar y tirar (una por test), así que no queda nada."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE FUNCTION entidad_normaliza_nif() RETURNS trigger AS $$ "
                "BEGIN NEW.nif := replace(NEW.nif, '-', ''); RETURN NEW; END; "
                "$$ LANGUAGE plpgsql"
            )
            cur.execute(
                "CREATE TRIGGER entidad_normaliza_nif BEFORE INSERT ON entidad "
                "FOR EACH ROW EXECUTE FUNCTION entidad_normaliza_nif()"
            )
        assert self._triggers_de(conn, "entidad") == {"entidad_normaliza_nif"}
        # Y no se lo inventa para la tabla de al lado: un escáner que
        # devolviera todos los triggers de la base pasaría lo anterior.
        assert self._triggers_de(conn, "entidad_nombre") == set()
        conn.rollback()

    def test_el_escaner_ve_una_regla_cuando_la_hay(self, conn):
        """Lo mismo para la otra mitad: `pg_rewrite` guarda además la regla
        `_RETURN` de cada vista, y el filtro que la excluye podría estar
        excluyendo de más."""
        with conn.cursor() as cur:
            cur.execute(
                "CREATE RULE entidad_no_borra AS ON DELETE TO entidad DO INSTEAD NOTHING"
            )
        assert self._reglas_de(conn, "entidad") == {"entidad_no_borra"}
        assert self._reglas_de(conn, "entidad_nombre") == set()
        conn.rollback()

    def test_lo_que_entra_en_nif_es_exactamente_lo_que_se_escribio(self, conn):
        """El complemento de comportamiento a las dos consultas de
        catálogo de arriba: un valor que la CHECK acepta sale de la tabla
        **idéntico**. Si algo lo reescribiera de camino -- normalizando
        guiones, recortando espacios, pasando a mayúsculas -- este test lo
        ve sin necesidad de saber qué lo hizo."""
        for valor in ("Q2866001G", "U02560001", "12345678Z"):
            _insertar_entidad(
                conn, nif=valor, id_persona=None, nombre_preferido=f"E-{valor}"
            )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT nif FROM entidad ORDER BY nif")
            assert [f[0] for f in cur.fetchall()] == [
                "12345678Z",
                "Q2866001G",
                "U02560001",
            ]


@pytest.mark.db
class TestEsUteYFormaJuridicaDivergenYSeSabeDonde:
    """**Mayor 1 de la re-revisión.** El cambio de `forma_juridica` de la
    ronda anterior partió la identidad `es_ute = (forma_juridica = 'U')`
    que `postproceso/01-derivadas.md` define y que el comentario de la
    migración afirmaba seguir cumpliendo. Medido: **3 de 6 filas
    divergen**.

    La decisión, argumentada en la migración: **se conserva
    `es_ute = (left(nif,1) = 'U')`** y lo que se retira es la afirmación
    falsa. Para un NIF de persona física, `false` no es un valor por
    defecto, es **conocimiento**: un DNI no es una UTE, y decirlo no
    inventa nada. La identidad del spec se rompe porque `forma_juridica`
    pasó a significar "forma jurídica **cuando la hay**", y la ausencia de
    forma jurídica no es ausencia de saber sobre si es una UTE.

    Este test fija la divergencia **exactamente donde está**, para que no
    pueda crecer en silencio: las dos expresiones coinciden en todo salvo
    en los NIF de persona física, donde la columna dice `false` y la regla
    del spec daría NULL. Si algún día coincidieran del todo, o divergieran
    en otro sitio, esto se cae."""

    def test_la_divergencia_es_exactamente_la_poblacion_de_persona_fisica(self, conn):
        filas = [
            ("U02560001", "una UTE: las dos expresiones dicen true"),
            ("Q2866001G", "persona jurídica que no es UTE: las dos dicen false"),
            ("12345678Z", "DNI"),
            ("X1234567L", "NIE"),
            ("K2866001G", "menor de 14 años"),
        ]
        for valor, _ in filas:
            _insertar_entidad(
                conn, nif=valor, id_persona=None, nombre_preferido=f"E-{valor}"
            )
        _insertar_entidad(conn, **ENTIDAD_SIN_NIF)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute(
                "SELECT nif, es_ute, (forma_juridica = 'U') "
                "FROM entidad ORDER BY nif NULLS LAST"
            )
            observado = cur.fetchall()

        divergen = {
            fila[0] for fila in observado if fila[1] is not fila[2] and fila[1] != fila[2]
        }
        assert divergen == {"12345678Z", "X1234567L", "K2866001G"}, (
            "la divergencia entre `es_ute` y la regla `forma_juridica = 'U'` "
            "de 01-derivadas.md tiene que ser EXACTAMENTE la población de NIF "
            "de persona física, ni más ni menos"
        )

    def test_donde_hay_forma_juridica_las_dos_expresiones_coinciden(self, conn):
        """La otra mitad: fuera de esa población, la regla del spec sigue
        valiendo letra a letra. Es lo que hace que la divergencia sea
        acotada y no un desacuerdo general."""
        for inicial in _ALFABETO_Y_DIGITOS:
            candidato = f"{inicial}2866001G"
            if not _es_forma_publicada(candidato):
                continue
            _insertar_entidad(
                conn, nif=candidato, id_persona=None, nombre_preferido=f"E{inicial}"
            )
        conn.commit()
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM entidad "
                "WHERE forma_juridica IS NOT NULL "
                "AND es_ute IS DISTINCT FROM (forma_juridica = 'U')"
            )
            assert cur.fetchone() == (0,)


@pytest.mark.db
class TestDefaultSeNombraPeroNoSeEscribe:
    """**Menor 4 de la re-revisión.** El apartado (1)(iii) de la migración
    afirma que un `INSERT` **sí** puede nombrar una columna generada con
    `DEFAULT` (la primera versión decía lo contrario, que era falso). La
    afirmación nueva es cierta y seguía sin test -- y en un fichero que se
    congela, una afirmación sobre comportamiento sin test es lo mismo que
    la que se acaba de corregir, con mejor suerte."""

    def test_insertar_con_default_deja_que_la_columna_se_calcule(self, conn):
        conn.execute(
            "INSERT INTO entidad "
            "  (clave, nif, id_persona, forma_juridica, es_ute, "
            "   nombre_preferido, nombre_preferido_fuente) "
            "VALUES (DEFAULT, 'U02560001', DEFAULT, DEFAULT, DEFAULT, "
            "        'UNA UTE REAL', 'bdns')"
        )
        # Se comprueba ANTES de escribir la grafía y antes del COMMIT: si
        # `clave` dejara de calcularse, el fallo tiene que llegar por el
        # valor que esta clase vigila, no por la FK de `entidad_nombre`
        # tropezando después con una clave que no esperaba. (Encontrado
        # verificando esta misma ronda: la versión anterior se ponía roja
        # por `entidad_nombre_entidad_fk`, que es un síntoma y no la
        # propiedad.)
        with conn.cursor() as cur:
            cur.execute("SELECT clave, forma_juridica, es_ute FROM entidad")
            assert cur.fetchone() == ("nif:U02560001", "U", True)

        conn.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces) "
            "VALUES ('nif:U02560001', 'UNA UTE REAL', 'bdns', 1)"
        )
        conn.commit()
        assert _contar_entidades(conn) == 1
