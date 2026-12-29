"""El espejo en Python del esquema de `concesion` y `cuarentena`: qué fila se
aparta antes de tocar la base, cómo se reetiqueta lo que la base rechaza igual,
y que las dos definiciones coinciden contra el catálogo."""

from decimal import Decimal

import psycopg
import pytest
from psycopg.types.json import Jsonb

from boe_agent.db import concesiones_versionadas, cuarentena
from boe_agent.db.concesiones_versionadas import FilaIncoherente, vigentes
from boe_agent.db.cuarentena import CUARENTENA_INSERTADA, cuarentena_pendiente
from boe_agent.dominio import mascara
from boe_agent.dominio.errores import ErrorIngesta
from boe_agent.parseo.concesiones import (
    INVARIANTE_VALOR_FUERA_DE_RANGO,
    Concesion,
    PersonaFisicaEnL1,
)

from tests.apoyo.almacen_l1 import (
    FETCHED_AT,
    ORG_CON_ASTERISCO,
    PERSONA_ENMASCARADA,
    VENTANA,
    Recolector,
    cuarentenar,
    filas_de_concesion,
    guardar,
    insertar_l0_pagina,
    organizaciones,
    reparto_esperado,
    version_por_id,
)
from tests.apoyo.catalogo import restricciones_e_indices_de
from tests.apoyo.concesiones import parsear_todos
from tests.apoyo.espia_sql import EspiaSQL


@pytest.fixture
def conn(conexion_migrada):
    """Conexión con las migraciones aplicadas (0001..0007)."""
    return conexion_migrada


@pytest.mark.db
class TestFilaIncoherente:
    """`FilaIncoherente` envuelve las violaciones de restricción de
    `concesion`/`cuarentena` que están clasificadas, con un mensaje que
    nombra la fila y la restricción. Una restricción sin clasificar sube
    en crudo: ante la duda, que se vea."""

    def test_una_cadena_obligatoria_vacia_se_reetiqueta(self, conn):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(FilaIncoherente) as excinfo:
            guardar(conn, [concesion._replace(cod_concesion="")])
        conn.rollback()

        assert "concesion_cod_concesion_no_vacio" in str(excinfo.value)
        assert str(concesion.id) in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, psycopg.errors.CheckViolation)

    def test_es_un_error_ingesta_pero_describe_un_bug_nuestro(self, conn):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(ErrorIngesta):
            guardar(conn, [concesion._replace(convocatoria="")])
        conn.rollback()

    def test_si_el_espejo_deja_de_coincidir_el_mensaje_no_culpa_al_filtro(
        self, conn, monkeypatch
    ):
        """La rama de `traducir` para las cuatro CHECK espejadas. Con el
        espejo bien puesto es inalcanzable -- por construcción: replica el
        mismo predicado --, así que para ejercitarla hay que hacerlos
        discrepar a propósito: se le cambia el carácter que mira y se le
        cuela un asterisco.

        Se monkeypatchea `boe_agent.dominio.mascara.MASCARA`, no una copia local
        de `concesiones_versionadas.py` -- desde la consolidación del predicado de la máscara,
        `concesiones_versionadas.py` ya no tiene una: `es_mascara_inicial`/`contiene_mascara`
        son, literalmente, las funciones de `boe_agent.dominio.mascara`
        (`tests/dominio/test_mascara.py::TestLasTresImportacionesComparten`), y
        ambas resuelven `MASCARA` en el espacio de nombres de ese módulo
        en el momento de la llamada -- así que tocarla ahí es suficiente
        para que el espejo deje de ver '*', sin que haga falta (ni sea
        posible) apuntar a un atributo de `l1`.

        Lo que se afirma es lo que la revisión pedía (C-1, punto 3): el
        mensaje **no** dice que el filtro de alcance haya fallado, ni
        escala a `PersonaFisicaEnL1`, porque en ese punto no se sabe dónde
        estaba el asterisco. Dice que los dos predicados han divergido,
        que es lo único cierto ahí."""
        monkeypatch.setattr(mascara, "MASCARA", "☢")  # el espejo deja de ver '*'
        (concesion,) = parsear_todos(organizaciones(1))

        with pytest.raises(FilaIncoherente) as excinfo:
            guardar(conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)])
        conn.rollback()

        mensaje = str(excinfo.value)
        assert not isinstance(excinfo.value, PersonaFisicaEnL1)
        assert "concesion_beneficiario_no_enmascarado" in mensaje
        assert "espejo" in mensaje
        assert "filtro de alcance" not in mensaje

    def test_las_restricciones_espejadas_estan_clasificadas(self):
        """El subconjunto tiene que serlo de verdad: si un nombre de
        `RESTRICCIONES_ESPEJADAS_EN_PYTHON` no estuviera en
        `RESTRICCIONES_DE_ESTE_CODIGO`, el test de completitud contra el
        catálogo lo daría por no clasificado.

        **Y es el único que vigila el espejo cuando se renombra una CHECK**
        (revisión adversaria de la ronda 2 de la poda, 2026-10-14; la ronda lo
        había borrado como duplicado). El test de completitud obliga a poner el
        nombre nuevo en `RESTRICCIONES_DE_ESTE_CODIGO`, `TestElEspejo` en
        `CHECK_DE_MASCARA`, y nada obliga a ponerlo en este conjunto: con el
        nombre viejo aquí, `traducir` diagnosticaría esa CHECK como fallo de
        este código y no como espejo que dejó de coincidir. Con
        `cuarentena_detalle_no_enmascarad` en lugar del nombre real, sólo este
        test se pone rojo."""
        assert (
            concesiones_versionadas.RESTRICCIONES_ESPEJADAS_EN_PYTHON <= concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO
        )

    def test_un_not_null_sube_en_crudo(self, conn):
        """Una `NotNullViolation` no trae `constraint_name` en su
        diagnóstico -- no hay nombre por el que clasificarla -- así que
        sube tal cual. Es la dirección segura y está comprobada, no
        supuesta."""
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(psycopg.errors.NotNullViolation) as excinfo:
            guardar(conn, [concesion._replace(nivel1=None)])
        conn.rollback()

        assert not isinstance(excinfo.value, ErrorIngesta)
        assert excinfo.value.diag.constraint_name is None

    def test_una_restriccion_sin_clasificar_sube_en_crudo(self, conn):
        """Se añade una restricción que ninguno de los dos conjuntos
        conoce y se comprueba que NO se reetiqueta. Es la mitad del test
        de completitud que el catálogo no puede dar: que la dirección por
        defecto sea la segura."""
        conn.execute(
            "ALTER TABLE concesion ADD CONSTRAINT concesion_prueba_sin_clasificar "
            "CHECK (importe < 1000000)"
        )
        conn.commit()

        (concesion,) = parsear_todos(organizaciones(1))
        grande = concesion._replace(
            importe=Decimal("2000000"), ayuda_equivalente=Decimal("2000000")
        )
        with pytest.raises(psycopg.errors.CheckViolation) as excinfo:
            guardar(conn, [grande])
        conn.rollback()

        assert not isinstance(excinfo.value, ErrorIngesta)
        assert excinfo.value.diag.constraint_name == "concesion_prueba_sin_clasificar"


# --- el espejo de la máscara: C-1 -------------------------------------------

@pytest.mark.db
class TestElAsteriscoNoInicialNoEsUnaPersonaFisica:
    """Revisión, C-1 (a). El filtro de alcance mira
    `beneficiario.strip().startswith("*")`; la CHECK mira `'%*%'`. En el
    hueco entre los dos predicados vive una organización legítima cuyo
    nombre lleva un asterisco en medio.

    Antes de esta ronda, esa fila salía como `PersonaFisicaEnL1` -- que
    afirma que el filtro de alcance falló, cuando no falló; que hay una
    persona física, cuando no la hay; y que, por lo que la tarea 5 hace
    con ese nombre, **aborta la ventana entera para siempre**, porque cada
    reintento reproduce el mismo fallo.

    Ahora el espejo en Python decide por la POSICIÓN del asterisco, que es
    algo que la excepción de Postgres no puede saber porque no trae el
    valor."""

    def test_una_organizacion_con_asterisco_en_medio_no_aborta_la_ventana(self, conn):
        concesiones = parsear_todos(organizaciones(4))
        concesiones[1] = concesiones[1]._replace(
            beneficiario_raw=ORG_CON_ASTERISCO
        )

        reparto = guardar(conn, concesiones)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["nuevas"] == 3
        assert reparto["lapidas"] == 0
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_el_rechazo_trae_el_invariante_y_un_detalle_sin_el_texto_crudo(self, conn):
        """El `detalle` va derecho a `cuarentena.detalle`, que tiene su
        propia CHECK contra el asterisco -- así que no puede llevarlo. Y
        tampoco puede llevar el nombre: por si el asterisco fuera, después
        de todo, una máscara, el texto ofensor no se copia a ninguna capa.
        Quien lo necesite lo tiene en L0."""
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(
            conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)]
        )
        conn.commit()

        (rechazo,) = reparto["rechazos"]
        assert rechazo.id == concesion.id
        assert rechazo.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "*" not in rechazo.detalle
        assert "ESTRELLA" not in rechazo.detalle
        assert "beneficiario_raw" in rechazo.detalle

    def test_un_rechazo_se_puede_poner_en_cuarentena_tal_cual(self, conn):
        """El circuito completo que la tarea 5 tiene que cerrar: lo que
        `guardar_concesiones` devuelve entra en `poner_en_cuarentena` sin
        tocarlo. Si el `detalle` no fuera aceptable para esa tabla, el
        registro no quedaría en ninguna parte."""
        insertar_l0_pagina(conn)
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(
            conn, [concesion._replace(beneficiario_raw=ORG_CON_ASTERISCO)]
        )
        (rechazo,) = reparto["rechazos"]

        assert cuarentenar(
            conn,
            id_origen=rechazo.id,
            invariante=rechazo.invariante,
            detalle=rechazo.detalle,
        ) == CUARENTENA_INSERTADA
        conn.commit()

        (fila,) = cuarentena_pendiente(conn, ventana=VENTANA)
        assert fila.id_origen == concesion.id
        assert fila.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO

    def test_un_rechazo_no_entierra_la_version_que_ya_estaba(self, conn):
        """La otra mitad del requisito: no desaparecer en silencio. Si el
        registro ya tenía una versión vigente, sigue viva con sus valores
        anteriores -- su importe sigue cuadrando el total del organismo --
        y la anomalía queda en cuarentena. Sin la exclusión del paso de
        lápidas, la versión buena quedaría enterrada porque la nueva no se
        pudo escribir."""
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        antes = version_por_id(conn)

        renombrada = parsear_todos(organizaciones(3))
        renombrada[0] = renombrada[0]._replace(beneficiario_raw=ORG_CON_ASTERISCO)
        reparto = guardar(conn, renombrada)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["lapidas"] == 0
        assert version_por_id(conn) == antes
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_un_lote_entero_rechazado_no_es_un_lote_vacio_ni_lapida_nada(self, conn):
        """El caso límite del camino nuevo: cero escribibles pero el lote
        no está vacío. No es `LoteVacio` -- la proyección sí produjo
        registros, lo que pasa es que ninguno cabe -- y no puede lapidar
        nada, porque todos esos ids siguen viniendo de la fuente."""
        registros = organizaciones(2)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        antes = version_por_id(conn)

        todas_sucias = [
            c._replace(beneficiario_raw=ORG_CON_ASTERISCO)
            for c in parsear_todos(organizaciones(2))
        ]
        reparto = guardar(conn, todas_sucias)
        conn.commit()

        assert len(reparto["rechazos"]) == 2
        assert reparto["lapidas"] == 0
        assert reparto["nuevas"] == 0
        assert version_por_id(conn) == antes

    def test_un_beneficiario_enmascarado_al_principio_si_es_persona_fisica(self, conn):
        """La otra rama, y la que no se negocia (Global Constraint 1).
        Sube en crudo, no va a cuarentena, y **no** es `FilaIncoherente`:
        la tarea 5 la re-lanza sin capturarla."""
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1) as excinfo:
            guardar(conn, [concesion._replace(beneficiario_raw=PERSONA_ENMASCARADA)])
        conn.commit()  # sin rollback: la guarda lanza antes de tocar la base

        assert not isinstance(excinfo.value, FilaIncoherente)
        assert excinfo.value.__cause__ is None  # la lanza el espejo, no la base
        assert filas_de_concesion(conn) == []
        assert cuarentena_pendiente(conn) == []

    @pytest.mark.parametrize(
        "cambios",
        [
            # El espejo hace `strip()` antes de mirar la primera posición, igual
            # que `bdns.es_persona_fisica`.
            pytest.param({"beneficiario_raw": " " + PERSONA_ENMASCARADA}, id="tras_un_espacio"),
            pytest.param({"nif_beneficiario": "***7919**"}, id="nif"),
        ],
    )
    def test_una_mascara_inicial_sigue_siendo_persona_fisica(self, conn, cambios):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            guardar(conn, [concesion._replace(**cambios)])
        conn.commit()

    def test_un_asterisco_en_una_columna_sin_check_se_escribe(self, conn):
        """El espejo no puede ser MÁS estricto que el esquema. `nivel1`,
        `convocatoria` y las demás columnas de texto no tienen CHECK de
        máscara, así que un asterisco ahí es un valor legítimo y la fila
        se guarda. Replicar la máscara en todas ellas rechazaría filas que
        la base acepta, que es la otra forma de equivocarse."""
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(
            conn, [concesion._replace(convocatoria="PLAN * ESTRELLA 2026")]
        )
        conn.commit()

        assert reparto == reparto_esperado(nuevas=1)
        assert vigentes(conn, ventana=VENTANA)[0]["convocatoria"] == (
            "PLAN * ESTRELLA 2026"
        )

    def test_un_nul_en_un_campo_de_texto_es_un_rechazo_y_no_un_dataerror(self, conn):
        """Revisión, N-2. Un `NUL` de la fuente (que `json.loads` acepta y
        `l0_paginas.contenido`, siendo `text`, transporta) salía como
        `psycopg.DataError` -- ni `IntegrityError`, así que `traducir` no
        lo veía, ni `ErrorIngesta`, así que se llevaba la corrida por
        delante. Ahora va por el mismo canal que el asterisco no inicial."""
        concesiones = parsear_todos(organizaciones(3))
        concesiones[1] = concesiones[1]._replace(convocatoria="ABC\x00DEF")

        reparto = guardar(conn, concesiones)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["rechazos"][0].invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "NUL" in reparto["rechazos"][0].detalle
        assert reparto["nuevas"] == 2


@pytest.mark.db
class TestEnterosQueNoCabenEnSuColumna:
    """Re-revisión ronda 2, NUEVO-2. Tercera vía de la misma forma que el
    `NUL`: el parser comprueba `isinstance(valor, int)` y los `int` de
    Python no tienen tamaño, así que un `id` por encima de `2**63-1`
    produce una `Concesion` válida que Postgres rechaza con
    `NumericValueOutOfRange` — `DataError`, ni `IntegrityError` ni
    `ErrorIngesta`."""

    def test_un_id_que_no_cabe_en_bigint_es_un_rechazo(self, conn):
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(conn, [concesion._replace(id=2**63)])
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["rechazos"][0].invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        assert "no cabe en su columna" in reparto["rechazos"][0].detalle
        assert filas_de_concesion(conn) == []

    @pytest.mark.parametrize(
        ("campo", "valor"),
        [("id_persona", 2**63), ("id_convocatoria", 2**63), ("instrumento", 2**31)],
    )
    def test_cada_columna_tiene_el_rango_de_su_tipo(self, conn, campo, valor):
        """`instrumento` es `integer` en la migración, no `bigint`."""
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(conn, [concesion._replace(**{campo: valor})])
        conn.commit()
        assert len(reparto["rechazos"]) == 1

    def test_el_limite_exacto_de_bigint_se_acepta(self, conn):
        """El espejo no puede ser más estricto que la columna:
        `2**63 - 1` es un `bigint` legítimo y tiene que escribirse."""
        (concesion,) = parsear_todos(organizaciones(1))
        reparto = guardar(conn, [concesion._replace(id_persona=2**63 - 1)])
        conn.commit()

        assert reparto == reparto_esperado(nuevas=1)
        assert vigentes(conn, ventana=VENTANA)[0]["id_persona"] == 2**63 - 1


@pytest.mark.db
class TestLaMascaraInicialGanaAlResto:
    """Re-revisión ronda 2, NUEVO-3. El bucle miraba el `NUL` antes que la
    máscara, así que una fila con las dos cosas salía como `Rechazo` —
    o sea, a cuarentena— donde tocaba `PersonaFisicaEnL1`. Y el conductor
    manda a cuarentena todos los `Rechazo`, de modo que un registro de
    persona física acabaría con una fila en `cuarentena`, que es lo que la
    Global Constraint 1 prohíbe.

    No persistía ningún dato de la persona (el `detalle` lo construye este
    módulo, no copia el valor) y sólo se alcanza con una `Concesion`
    construida a mano —`parsear` lanza antes—, pero el orden correcto es
    gratis: la restricción del propietario gana a cualquier otra
    clasificación, siempre."""

    @pytest.mark.parametrize(
        "cambios",
        [
            pytest.param({"beneficiario_raw": PERSONA_ENMASCARADA + "\x00"}, id="mismo_campo"),
            # `cod_concesion` va antes en `Concesion._fields`, así que un bucle
            # por campo vería el NUL primero.
            pytest.param(
                {"cod_concesion": "A\x00B", "beneficiario_raw": PERSONA_ENMASCARADA},
                id="campo_anterior",
            ),
        ],
    )
    def test_una_mascara_inicial_gana_al_nul(self, conn, cambios):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            guardar(conn, [concesion._replace(**cambios)])
        conn.commit()
        assert cuarentena_pendiente(conn) == []

    def test_una_mascara_inicial_en_el_nif_gana_al_nul(self, conn):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            guardar(
                conn,
                [
                    concesion._replace(
                        nif_beneficiario="***7919**", convocatoria="A\x00B"
                    )
                ],
            )
        conn.commit()

    def test_una_mascara_inicial_gana_a_un_entero_desbordado(self, conn):
        (concesion,) = parsear_todos(organizaciones(1))
        with pytest.raises(PersonaFisicaEnL1):
            guardar(
                conn,
                [
                    concesion._replace(
                        id_persona=2**63, beneficiario_raw=PERSONA_ENMASCARADA
                    )
                ],
            )
        conn.commit()


@pytest.mark.db
class TestElFondoDeRed:
    """Re-revisión ronda 2, punto 2. El espejo es una lista de valores
    malos **conocidos**, y el conjunto de formas en que un valor puede ser
    inaceptable para el motor no está acotado por nada legible en la
    migración: el `NUL` y el desbordamiento no son CHECK sino el tipo, y
    la codificación no es siquiera cosa de Postgres. La advertencia de que
    la lista no estaba cerrada se cumplió en la propia re-revisión, que
    encontró dos vías más.

    Lo que generaliza no es otra entrada en la lista sino una red por
    **clase de excepción**: `DataError` -> `Rechazo`, con reinserción fila
    a fila sólo cuando el lote falla.

    El valor que se usa aquí es real, no inyectado: un `numeric` con
    200.001 dígitos que Postgres rechaza con `NumericValueOutOfRange`
    (`value overflows numeric format`). El espejo no lo ve —no mira los
    `Decimal`— y el parser tampoco. (Cómo llegaría desde la fuente, y por
    qué hoy no llega, en el report.)"""

    ENORME = Decimal("1E+200000")

    def _con_importe_enorme(self, concesion: Concesion) -> Concesion:
        # Las dos columnas al mismo valor para no tropezar antes con
        # `concesion_bandera_coherente`.
        return concesion._replace(
            importe=self.ENORME,
            ayuda_equivalente=self.ENORME,
            ayuda_supera_importe=False,
        )

    def test_una_via_que_el_espejo_no_preve_se_cuarentena_en_vez_de_tumbar(
        self, conn
    ):
        (concesion,) = parsear_todos(organizaciones(1))
        # El espejo la da por escribible: es la premisa del test.
        assert concesiones_versionadas._revisar_escribible(self._con_importe_enorme(concesion)) is None

        recolector = Recolector()
        reparto = guardar(
            conn, [self._con_importe_enorme(concesion)], cuarentenar=recolector
        )
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert len(recolector.recibidos) == 1
        assert reparto["nuevas"] == 0
        assert "NumericValueOutOfRange" in reparto["rechazos"][0].detalle
        assert "fondo de red" in reparto["rechazos"][0].detalle
        assert filas_de_concesion(conn) == []

    def test_el_resto_del_lote_si_se_escribe(self, conn):
        """La reinserción fila a fila: la mala se aparta, las buenas
        entran, y los contadores describen lo que de verdad pasó."""
        concesiones = parsear_todos(organizaciones(4))
        concesiones[2] = self._con_importe_enorme(concesiones[2])

        reparto = guardar(conn, concesiones)
        conn.commit()

        assert reparto["nuevas"] == 3
        assert len(reparto["rechazos"]) == 1
        assert len(vigentes(conn, ventana=VENTANA)) == 3

    def test_una_corregida_que_la_red_aparta_conserva_su_version_anterior(
        self, conn
    ):
        """El motivo de meter **el cierre** dentro del savepoint y no sólo
        la inserción. Si el cierre se quedara fuera, una fila `corregida`
        cuya inserción falla dejaría su versión anterior cerrada y ninguna
        nueva: el registro desaparecería de `vigentes` sin que nada lo
        dijera, que es el mismo daño del que protege la exclusión de los
        rechazados en el paso de lápidas."""
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()
        antes = version_por_id(conn)

        # Tiene que ser una `corregida` de verdad -- crudo distinto, y por
        # tanto `content_hash` distinto -- antes de meterle el importe que
        # la base no admite. Si sólo se cambiara el `Decimal` con
        # `_replace`, los dos hashes seguirían coincidiendo y la fila sería
        # `sin_cambios`: no habría inserción y no habría nada que probar.
        crudos = organizaciones(3)
        crudos[1]["importe"] = 99.0
        crudos[1]["ayudaEquivalente"] = 99.0
        segunda = parsear_todos(crudos)
        segunda[1] = self._con_importe_enorme(segunda[1])
        reparto = guardar(conn, segunda)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["corregidas"] == 0
        assert reparto["sin_cambios"] == 2
        assert reparto["lapidas"] == 0
        assert version_por_id(conn) == antes
        assert len(filas_de_concesion(conn)) == 3

    def test_cada_superviviente_de_la_red_cuenta_con_SU_estado(self, conn):
        """El contador del camino lento, con dos estados a la vez.

        `_escribir_fila_a_fila` hace `contadores[_CONTADOR[entrada.estado]]
        += 1`, y hasta aquí ningún test podía distinguir eso de un
        `ESTADO_NUEVA` fijo: los lotes que recorren la red o son todos
        nuevos, o su única `corregida` es justo la fila que la red aparta.
        Aquí sobrevive una `corregida` al lado de una `sin_cambios` y de la
        que cae, así que los tres números dicen cosas distintas."""
        registros = organizaciones(3)
        guardar(conn, parsear_todos(registros))
        conn.commit()

        # Las DOS que se tocan tienen que ser `corregida` de verdad --crudo
        # distinto, luego `content_hash` distinto--. Con `_replace` a secas
        # los dos hashes coincidirían, la fila saldría `sin_cambios`, no se
        # insertaría y no habría red que recorrer: es el mismo tropiezo que
        # documenta `test_una_corregida_que_la_red_aparta...`, y lo volví a
        # dar aquí.
        crudos = organizaciones(3)
        for i in (0, 2):
            crudos[i]["importe"] = 77.0
            crudos[i]["ayudaEquivalente"] = 77.0
        segunda = parsear_todos(crudos)
        segunda[2] = self._con_importe_enorme(segunda[2])  # la que tumba el lote

        reparto = guardar(conn, segunda)
        conn.commit()

        assert len(reparto["rechazos"]) == 1
        assert reparto["corregidas"] == 1
        assert reparto["sin_cambios"] == 1
        assert reparto["nuevas"] == 0
        assert reparto["lapidas"] == 0

    def test_el_camino_rapido_no_reinserta_fila_a_fila(self, conn, monkeypatch):
        """La red es un camino lento que sólo se recorre cuando salta un
        `DataError`. Sin esta comprobación, reinsertar siempre fila a fila
        pasaría todos los demás tests igual."""
        espia = EspiaSQL(monkeypatch)
        guardar(conn, parsear_todos(organizaciones(5)))
        conn.commit()

        assert len(espia.de_tipo("INSERT")) == 1  # un solo executemany
        assert espia.de_tipo("ROLLBACK") == []


@pytest.mark.db
class TestElEspejoCoincideConElEsquema:
    """Lo único que sostiene que `RESTRICCIONES_DE_LA_FUENTE` siga vacío:
    que el predicado en Python y lo que el motor acepta coincidan, valor a
    valor, en **las cuatro** columnas espejadas.

    La versión anterior de este módulo afirmaba lo mismo apoyándose en
    "0 de 291 organizaciones del fixture llevan un asterisco", que es una
    inferencia sobre texto libre rellenado por 291 administraciones, no
    una medición de la propiedad -- y la revisión encontró el
    contraejemplo. Esto no infiere nada: pregunta a la base.

    **Extendido a las cuatro en la ronda 2 (NUEVO-4).** La ronda anterior
    sólo cubría `concesion.beneficiario_raw`, y el agujero de NUEVO-1
    vivía exactamente en una de las otras tres
    (`cuarentena.parcial`): el predicado de Python sobre `parcial` no era
    "lo que Postgres acepta en un `jsonb`" sino "lo que queda en una
    cadena después de `json.dumps`", y `json.dumps` escapa el `NUL`. Sólo
    preguntándole a la base valor a valor se ve esa diferencia -- y esta
    parametrización, tal como está, la habría visto.

    "Refuse" incluye las dos maneras: `CheckViolation` (la máscara) y
    `DataError` (el `NUL`). Que el motor rechace por una vía o por otra no
    cambia lo que el módulo tiene que saber, que es si puede escribirlo.

    Una `CheckViolation`, en cambio, tiene que traer el nombre de la CHECK de
    máscara de esa columna (`CHECK_DE_MASCARA`): es el nombre lo que
    `traducir` busca en `RESTRICCIONES_ESPEJADAS_EN_PYTHON`, y dos CHECK con
    los nombres cruzados rechazarían los mismos valores con el catálogo igual
    de completo. Lo afirmaban, valor a valor, los rechazos de
    `test_concesiones_versionadas_esquema.py`, podados el 2026-10-13 a favor
    de esta igualdad, que inserta en crudo los mismos valores. Desde el
    2026-10-14 también los dos que no insertaba: la máscara con forma de NIF
    sin espacios y el asterisco dentro de una palabra."""

    #: La CHECK que tiene que rechazar el asterisco en cada columna espejada.
    CHECK_DE_MASCARA = {
        ("concesion", "beneficiario_raw"): "concesion_beneficiario_no_enmascarado",
        ("concesion", "nif_beneficiario"): "concesion_nif_beneficiario_no_enmascarado",
        ("cuarentena", "detalle"): "cuarentena_detalle_no_enmascarado",
        ("cuarentena", "parcial"): "cuarentena_parcial_no_enmascarado",
    }

    VALORES = [
        "J44511038 UNA ORGANIZACION SL",
        ORG_CON_ASTERISCO,
        PERSONA_ENMASCARADA,
        " " + PERSONA_ENMASCARADA,
        "7919***** ORGANIZACION",
        "TERMINA EN ASTERISCO *",
        "* EMPIEZA POR ASTERISCO",
        # Los dos que faltaban (segunda verificación de los borrados de la
        # ronda 2, 2026-10-14): una máscara con forma de NIF, sin espacios,
        # que es lo que llega a `nif_beneficiario` (con una CHECK que dejara
        # pasar el asterisco cuando no hay espacio, la tanda entera seguía
        # verde), y un asterisco dentro de una palabra.
        "***7919**",
        "ORG A*B SL",
        "CON UN NUL EN MEDIO \x00 Y MAS TEXTO",
        "\x00EMPIEZA POR NUL",
    ]

    def _rechaza_concesion(self, conn, columna: str, valor: str) -> bool:
        fila = {
            "id": 1,
            "cod_concesion": "C",
            "fecha_concesion": "2026-09-03",
            "fecha_alta": "2026-09-03",
            "beneficiario_raw": "B",
            "id_persona": 1,
            "importe": 0,
            "ayuda_equivalente": 0,
            "ayuda_supera_importe": False,
            "instrumento": 1,
            "instrumento_raw": "i",
            "id_convocatoria": 1,
            "numero_convocatoria": "n",
            "convocatoria": "c",
            "nivel1": "N1",
            "tiene_proyecto": False,
            "content_hash": "a" * 64,
            "fila_hash": "b" * 64,
            "source_url": "u",
            "parser_version": "p",
        }
        fila[columna] = valor
        marcas = ", ".join(f"%({c})s" for c in fila)
        try:
            conn.execute(
                f"INSERT INTO concesion ({', '.join(fila)}) VALUES ({marcas})", fila
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.CHECK_DE_MASCARA[("concesion", columna)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    def _rechaza_cuarentena(self, conn, columna: str, valor) -> bool:
        insertar_l0_pagina(conn)
        fila = {
            "fuente": "bdns",
            "endpoint": "concesiones/busqueda",
            "ventana": VENTANA,
            "page_size": 200,
            "pagina": 0,
            "fetched_at": FETCHED_AT,
            "posicion": 0,
            "id_origen": 1,
            "invariante": "instrumento_desconocido",
            "detalle": "d",
            "parcial": None,
            "parser_version": "p",
        }
        fila[columna] = valor
        marcas = ", ".join(f"%({c})s" for c in fila)
        try:
            conn.execute(
                f"INSERT INTO cuarentena ({', '.join(fila)}) VALUES ({marcas})", fila
            )
        except psycopg.errors.CheckViolation as exc:
            conn.rollback()
            assert exc.diag.constraint_name == self.CHECK_DE_MASCARA[("cuarentena", columna)]
            return True
        except psycopg.errors.DataError:
            conn.rollback()
            return True
        conn.rollback()
        return False

    @pytest.mark.parametrize("valor", VALORES)
    @pytest.mark.parametrize("columna", ["beneficiario_raw", "nif_beneficiario"])
    def test_concesion_el_espejo_y_la_base_dicen_lo_mismo(self, conn, columna, valor):
        assert concesiones_versionadas.texto_sucio(valor) == self._rechaza_concesion(conn, columna, valor)

    @pytest.mark.parametrize("valor", VALORES)
    def test_cuarentena_detalle_el_espejo_y_la_base_dicen_lo_mismo(self, conn, valor):
        assert concesiones_versionadas.texto_sucio(valor) == self._rechaza_cuarentena(
            conn, "detalle", valor
        )

    @pytest.mark.parametrize("valor", VALORES)
    def test_cuarentena_parcial_el_espejo_y_la_base_dicen_lo_mismo(self, conn, valor):
        """La que habría encontrado NUEVO-1: con la versión anterior de
        `cuarentena._sanear`, `json.dumps` escapaba el `NUL` y el
        predicado decía "limpio" mientras la base devolvía
        `UntranslatableCharacter`."""
        parcial = {"instrumento": valor}
        assert concesiones_versionadas.texto_sucio(parcial) == self._rechaza_cuarentena(
            conn, "parcial", Jsonb(parcial)
        )

    @pytest.mark.parametrize("valor", VALORES)
    def test_el_espejo_separa_persona_fisica_de_rechazo(self, conn, valor):
        """Y, de los que la base rechaza, cuáles son de verdad el patrón
        de enmascarado: los que empiezan por asterisco tras `strip()`."""
        (concesion,) = parsear_todos(organizaciones(1))
        fila = concesion._replace(beneficiario_raw=valor)

        if valor.strip().startswith("*"):
            with pytest.raises(PersonaFisicaEnL1):
                concesiones_versionadas._revisar_escribible(fila)
            return

        rechazo = concesiones_versionadas._revisar_escribible(fila)
        if concesiones_versionadas.texto_sucio(valor):
            assert rechazo is not None
            assert rechazo.invariante == INVARIANTE_VALOR_FUERA_DE_RANGO
        else:
            assert rechazo is None


# --- completitud contra el catálogo -----------------------------------------


@pytest.mark.db
class TestCompletitudDeLosRangosEnteros:
    """Ronda 3. `_RANGOS_ENTEROS` era, hasta esta ronda, **una lista de
    columnas conocidas que se creía completa**: los límites estaban
    comprobados contra la base valor a valor, pero nada ataba que la lista
    de columnas enteras fuese la lista de columnas enteras. Si alguien
    añadía una columna `integer`, el espejo no la cubría, sólo la recogía
    el fondo de red, y el diagnóstico se perdía sin que nada avisara. Es la
    misma forma de defecto que esta unidad lleva quince instancias
    persiguiendo, aplicada a los tipos en vez de a las restricciones.

    La verdad está en el catálogo, así que se le pregunta: qué columnas de
    `concesion` y `cuarentena` son de verdad enteras, y con qué ancho. (La
    comprobación valor a valor contra la base, en `TestEnterosQueNoCabenEnSuColumna`,
    se podó el 2026-10-13: cada mutación de un rango o del tipo de una columna
    que veía la pone roja también `test_cada_rango_coincide_con_el_ancho_de_su_tipo`.)

    **Las dos columnas `GENERATED ALWAYS AS IDENTITY` quedan fuera, y no
    por una lista de nombres escrita a mano**: se excluyen preguntando al
    propio catálogo (`attidentity <> ''`). Las genera Postgres, este
    módulo nunca las escribe y no hay ningún valor nuestro que comprobar.
    Si mañana una de ellas dejara de ser identity, este test la exigiría
    en `_RANGOS_ENTEROS`."""

    #: El ancho de cada tipo entero de PostgreSQL, para comparar el rango
    #: declarado contra el tipo real de la columna. `int2` no lo usa
    #: ninguna columna hoy y está porque el tipo existe: si alguien
    #: declarase un `smallint`, el test tiene que poder juzgarlo en vez de
    #: reventar con un `KeyError` que no dice nada.
    _ANCHOS = {
        "int2": (-(2**15), 2**15 - 1),
        "int4": (-(2**31), 2**31 - 1),
        "int8": (-(2**63), 2**63 - 1),
    }

    #: Los rangos que declaran los dos almacenes, por `(tabla, columna)`.
    DECLARADOS = {
        (tabla, columna): rango
        for tabla, rangos in (
            (concesiones_versionadas.TABLA, concesiones_versionadas._RANGOS_ENTEROS),
            (cuarentena.CUARENTENA, cuarentena._RANGOS_ENTEROS),
        )
        for columna, rango in rangos.items()
    }

    def _columnas_enteras(self, conn) -> dict[tuple[str, str], str]:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT cl.relname, a.attname, t.typname "
                "FROM pg_attribute a "
                "JOIN pg_class cl ON cl.oid = a.attrelid "
                "JOIN pg_type t ON t.oid = a.atttypid "
                "WHERE cl.relname = ANY(%s) "
                "AND a.attnum > 0 AND NOT a.attisdropped "
                "AND t.typname = ANY(%s) "
                # Las identity las genera Postgres: este módulo no escribe
                # ningún valor suyo que pudiera no caber. Las generadas
                # (`retraso_publicacion`, `0017`), por lo mismo.
                "AND a.attidentity = '' AND a.attgenerated = ''",
                (["concesion", "cuarentena"], list(self._ANCHOS)),
            )
            return {(tabla, columna): tipo for tabla, columna, tipo in cur.fetchall()}

    def test_rangos_enteros_cubre_exactamente_las_columnas_enteras(self, conn):
        catalogo = self._columnas_enteras(conn)

        assert set(self.DECLARADOS) == set(catalogo), (
            "columnas enteras sin rango declarado: "
            f"{sorted(set(catalogo) - set(self.DECLARADOS))}; "
            "rangos declarados que ya no son columnas enteras: "
            f"{sorted(set(self.DECLARADOS) - set(catalogo))}"
        )

    def test_cada_rango_coincide_con_el_ancho_de_su_tipo(self, conn):
        """No basta con que la columna esté en la lista: el rango tiene que
        ser el de su tipo. Un `integer` declarado aquí como `bigint` haría
        que el espejo diera por escribible un valor que la columna
        rechaza, y el diagnóstico se perdería igual -- sólo que en un caso
        más difícil de ver."""
        for clave, tipo in self._columnas_enteras(conn).items():
            assert self.DECLARADOS[clave] == self._ANCHOS[tipo], (clave, tipo)


@pytest.mark.db
class TestCompletitudClasificacion:
    """El test que el brief pide: **toda** restricción de `concesion` y de
    `cuarentena` está clasificada en uno de los dos conjuntos.

    El recurso era el de `TestCompletitudRestricciones` en
    `tests/db/test_concesiones_versionadas_esquema.py`, que se podó el
    2026-10-13 porque sus listas a mano repetían lo que esta clase exige
    contra el catálogo, en los dos sentidos: la versión ya ampliada --
    `pg_constraint` con los cinco `contype` **más** los índices
    sueltos de `pg_index`/`pg_class`. La versión vieja de
    `test_conteos.py` filtraba por `contype = 'c'` y dejaba escapar UNIQUE,
    FOREIGN KEY, PRIMARY KEY e índices sueltos, y en estas dos tablas eso
    serían `cuarentena_grano`, `cuarentena_l0_paginas_fk`, las dos primary
    key y `concesion_id_actual_idx` -- el índice que sostiene "una sola
    versión vigente por id", o sea la pieza central de este módulo.

    `NOT NULL` queda fuera de esta red **y se dice por qué**: no tiene
    nombre de restricción (vive en `pg_attribute.attnotnull`), así que una
    `NotNullViolation` no trae `constraint_name` por el que clasificarla y
    sube siempre en crudo -- comprobado en
    `TestFilaIncoherente::test_un_not_null_sube_en_crudo`. Las columnas
    `NOT NULL` de estas dos tablas sí están atadas, en
    `tests/db/test_concesiones_versionadas_esquema.py::TestColumnasNotNull`."""

    def test_toda_restriccion_de_las_dos_tablas_esta_clasificada(self, conn):
        catalogo = restricciones_e_indices_de(
            conn, "concesion"
        ) | restricciones_e_indices_de(conn, "cuarentena")

        clasificadas = (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE
            | concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO
            | concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN
        )

        assert catalogo - clasificadas == set()
        assert clasificadas - catalogo == set()

    def test_los_tres_conjuntos_son_disjuntos(self):
        # El tercero lo añade la unidad 6 (O6-1) junto con el índice sobre
        # `fecha_concesion`: un índice no único no puede violarse, así que
        # decir de él que "sólo puede saltar por un fallo de este código"
        # sería afirmar algo que no puede pasar. Ver su comentario en `l1`.
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE & concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO == frozenset()
        )
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_LA_FUENTE & concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN == frozenset()
        )
        assert (
            concesiones_versionadas.RESTRICCIONES_DE_ESTE_CODIGO & concesiones_versionadas.INDICES_QUE_NO_RESTRINGEN == frozenset()
        )


@pytest.mark.db
class TestUnIdPersonaNoPositivoVaACuarentena:
    """El espejo en Python de `concesion_id_persona_positivo`, que la
    revisión de costuras de la unidad 5 añadió a `0007` (C-1).

    *(2026-10-16, E13: la revisión no la añadió. Su C-1 proponía cerrar la
    costura en `_revisar_escribible` o en `_resolver`; la CHECK de `0007` es
    decisión de la ronda de arreglo, que puso la defensa en tres sitios
    (`tests/db/test_entidades.py::TestUnIdPersonaNoPositivo`). Copia de C-1 en
    `docs/superpowers/notas-citadas/unidad-5-entidades/revision-rama-costuras.md`.)*

    **Esta clase existe porque la mutación la pidió.** Apagar la quinta
    comprobación de `_revisar_escribible` dejaba `tests/db/test_concesiones_versionadas_espejo.py` entero
    en verde: la CHECK del esquema sí estaba probada, y el espejo -- que es
    lo que convierte un aborto de ventana en una fila de cuarentena -- no lo
    vigilaba nadie. La diferencia entre los dos importa: sin el espejo, la
    `CheckViolation` llega desde la base y se lleva por delante la ventana
    entera; con él, la fila va a `cuarentena` y las otras 290 del día se
    escriben."""

    @pytest.mark.parametrize("valor", [0, -1])
    def test_no_se_escribe_y_vuelve_como_rechazo(self, conn, valor):
        (concesion,) = parsear_todos(organizaciones(1))
        recolector = Recolector()
        reparto = guardar(
            conn, [concesion._replace(id_persona=valor)], cuarentenar=recolector
        )

        assert reparto["nuevas"] == 0
        assert filas_de_concesion(conn) == []
        (rechazo,) = recolector.recibidos
        assert rechazo.id == concesion.id
        assert "id_persona" in rechazo.detalle
        assert str(valor) in rechazo.detalle

    def test_una_ventana_con_una_fila_mala_escribe_las_demas(self, conn):
        """Lo que el espejo compra, y es todo el motivo de que exista: la
        anomalía es un hecho sobre esa fila, no sobre la ventana."""
        concesiones = parsear_todos(organizaciones(5))
        malas = [concesiones[0]._replace(id_persona=0), *concesiones[1:]]
        recolector = Recolector()
        reparto = guardar(conn, malas, cuarentenar=recolector)

        assert reparto["nuevas"] == 4
        assert len(recolector.recibidos) == 1
        assert len(filas_de_concesion(conn)) == 4
