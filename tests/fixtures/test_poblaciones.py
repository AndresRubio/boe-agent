"""Las tres fixturas nuevas contienen la población que dicen contener.

**Por qué existe este fichero.** Dos de los tres criterios de «hecho
cuando» de la unidad 5 no tienen ni una sola instancia natural en
`concesiones_2026-09-03.json`: cero registros sin NIF (la cuota de no
atribuidos) y cero NIF con prefijo `U` (la bandera de UTE), sobre 291
organizaciones. Un test que afirmara «la cuota de no atribuidos es 0 %»
sobre esa población pasaría para siempre sin vigilar nada — el defecto de
la casa: *una guarda satisfecha mientras la propiedad que protege se
incumple*.

Estas tres fixturas traen poblaciones donde esos tests **sí pueden ponerse
rojos**. Y una fixture que perdiera silenciosamente sus grafías, su UTE o
sus registros sin NIF dejaría el criterio de aceptación vacío sin que nadie
se enterase. Por eso cada fichero está fijado **byte a byte** por su sha256
(`TestLaCapturaEstaCongelada`): tocar un registro o una cifra de la
cabecera pone el test rojo. Lo que queda debajo es lo que la huella no
puede ver, porque corre código: los predicados de `src/` (`extraer_nif`,
`es_ute`) y la guarda de persona física sobre esos registros.

*2026-10-13:* hasta esta fecha cada cifra se afirmaba dos veces, contra
los registros y contra la cabecera, y la URL y la fecha de captura se
comparaban como texto. Eran funciones puras de los bytes del fichero, así
que la huella las contiene todas.

La guarda de persona física **no vive aquí**: vive en
`guarda_persona_fisica.py`, porque la usan también el script de captura
(`capturar_unidad_5.py`) y cualquiera que recapture. `TestUnaSolaGuarda`
fija con `is` que sigue habiendo una sola definición.

Este fichero está bajo `tests/fixtures/` y no junto a los demás
`test_*.py` porque la tarea que lo escribió tenía esa frontera.

**Sobre moverlo a `tests/`.** La ronda 1 afirmó que costaba «sólo cambiar
`FIXTURES`», y era falso: al introducir `import guarda_persona_fisica` el
módulo pasó a depender de que pytest metiera `tests/fixtures/` en
`sys.path` —cosa que hacía sólo porque el directorio no era paquete—, de
modo que moverlo daba `ModuleNotFoundError` en la recogida. Se arregló
haciendo que `FIXTURES` fuese lo que se metía en `sys.path`.

**Desde 2026-09-16 la dependencia no existe.** `tests/fixtures/` es un
paquete como el resto de la suite, la guarda se importa por su ruta
(`from tests.fixtures import ...`) y no queda ningún `sys.path.insert`.
Mover este fichero vuelve a costar una línea (`FIXTURES = ... /
"fixtures"`), ahora porque la constante sólo sirve ya para encontrar los
`.json`, no para encontrar un módulo.

Ver `tests/fixtures/README.md` para la procedencia de cada fichero.
"""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest

from boe_agent.dominio.mascara import contiene_mascara
from boe_agent.dominio.nif import es_ute, extraer_nif, tiene_forma_de_persona_fisica

#: El directorio de fixturas, sólo para encontrar los `.json`. Si este
#: fichero se mueve a `tests/`, pasa a ser
#: `Path(__file__).resolve().parent / "fixtures"` y no hay nada más que
#: cambiar: ningún import depende ya de él.
FIXTURES = Path(__file__).resolve().parent

from tests.fixtures import guarda_persona_fisica  # noqa: E402 -- tras FIXTURES, que su comentario explica

#: Medidas sobre la captura del 2026-09-13: las cifras que los tests de
#: abajo recuentan con los predicados de `src/`. Son las que hacen
#: falsificables los criterios de la unidad 5.
#:
#: **Todas son propiedades de un fichero congelado, no de la fuente.**
#: Ninguna caduca, y ningún test de aquí toca la red. Las cifras que sí son
#: de una ventana móvil (`grafias_en_la_fuente`, `total_elements`) están en
#: la cabecera y **no se afirman**.
F1 = "concesiones_nif_Q2866001G.json"
F1_NIF = "Q2866001G"

F2 = "concesiones_nif_U02560001.json"
F2_REGISTROS = 180
F2_NIF = "U02560001"

F3 = "organizaciones_2025-11-20.json"
F3_SIN_NIF = 144
F3_CUOTA_PCT = 5.257
F3_ENTIDADES_SIN_NIF = 31
F3_UTES = 4

#: sha256 de los bytes de cada fixtura tal y como se comiteó. Ver
#: `TestLaCapturaEstaCongelada`.
HUELLAS = {
    F1: "4132071746c39106b79b919f200797fc01c58fc83c85e9d5a2ffacc337dde928",
    F2: "25fb201e99f98920ed8fa87c76d7a7af970ccd95b56d4561d2f6bf1261a38ba6",
    F3: "2ddba64f12abd456c976568770c478e5d147e0792bdfcf432f31e3aad28b515e",
}

#: Las tres fixturas de esta unidad. **`concesiones_2026-09-03.json` no
#: está, y el motivo hay que escribirlo**: sus 309 registros fabricados
#: llevan la máscara de BDNS *a propósito*, para que el filtro de persona
#: física tenga entrada que descartar y las cifras 600/291/309 signifiquen
#: algo. Pasarle el corte 1 daría 309 sospechas correctas y ningún
#: hallazgo. En un fichero cuyo tema es «una guarda satisfecha mientras la
#: propiedad se incumple», una exclusión sin motivo escrito se lee mal —
#: así que aquí está el motivo, y `test_la_guarda_detecta_la_fixture_vieja`
#: usa esos 309 como **columna de control** de que la guarda detecta lo que
#: dice detectar.
TODAS = (F1, F2, F3)
FIXTURE_VIEJA = "concesiones_2026-09-03.json"


def cargar(nombre: str) -> dict:
    return json.loads((FIXTURES / nombre).read_text(encoding="utf-8"))


def grafias(registros: list[dict]) -> Counter:
    return Counter(r["beneficiario"] for r in registros)


def primer_token(registro: dict) -> str:
    return registro["beneficiario"].split()[0].upper()


class TestLaCapturaEstaCongelada:
    """Cada fixtura es byte a byte la que se capturó.

    **Procedencia.** Las tres las escribió `capturar_unidad_5.py`
    (`capturar` y luego `construir`) el 2026-09-13, desde la API pública de
    BDNS, y entraron en git en `ecf028c` (unidad 5) sin que ningún commit
    las haya tocado después:

    - F1, `concesiones_nif_Q2866001G.json`: `concesiones/busqueda?page=0&
      pageSize=1000&nifCif=Q2866001G`, seis páginas, 5.867 registros en la
      fuente, 1.925 en el fichero (adelgazada: las 132 grafías no
      dominantes enteras y uno de cada 11 de la dominante);
    - F2, `concesiones_nif_U02560001.json`: `nifCif=U02560001`, una
      página, 180 registros, íntegra;
    - F3, `organizaciones_2025-11-20.json`: `page=0&pageSize=10000&
      fechaDesde=20%2F11%2F2025&fechaHasta=20%2F11%2F2025`, tres páginas,
      23.246 recibidos y 2.739 organizaciones tras el filtro de persona
      física.

    Las tres son verbatim, con 0 registros fabricados. El porqué de cada
    una está en `tests/fixtures/README.md`.

    **Qué sustituye** (2026-10-13). Las comprobaciones que sólo podían
    fallar si cambiaban estos bytes, porque no corrían código de nadie: los
    recuentos que la cabecera declara contra los registros
    (`verbatim + sinteticos`, grafías, organizaciones), la regla de
    adelgazamiento de F1, la aritmética de páginas y del día
    (`recibidos − descartados`), la URL de la página 0 y la fecha de
    captura. Cualquier edición que pusiera roja una de ellas cambia la
    huella, y la huella ve además las que ninguna miraba: un carácter de un
    registro cualquiera.

    **Quien recapture** (README, «Quien recapture tiene que») actualiza la
    huella aquí, en el mismo commit que el fichero nuevo. `construir`
    escribe la cabecera a partir de los registros, así que las cifras
    cuadran por construcción; lo que hay que mirar a mano es que la
    población siga siendo la que los tests de abajo necesitan."""

    @pytest.mark.parametrize("nombre", TODAS)
    def test_la_fixtura_es_la_capturada(self, nombre):
        huella = hashlib.sha256((FIXTURES / nombre).read_bytes()).hexdigest()
        assert huella == HUELLAS[nombre], (
            f"{nombre} ya no es el fichero capturado el 2026-09-13: si es una "
            f"recaptura, actualiza HUELLAS en el mismo commit"
        )


class TestUnaSolaGuarda:
    """La guarda está definida una vez y los dos llamantes comparten el
    objeto, no una copia con el mismo comportamiento.

    No es ceremonia: *los tests de comportamiento no pueden detectar una
    duplicación*, porque dos copias se comportan igual hasta el día exacto
    en que divergen — que es el día en que se comitea a una persona. Es el
    mismo test de identidad que `tests/dominio/test_mascara.py` y
    `tests/dominio/test_nif.py` hacen sobre sus módulos, y por la misma razón.
    """

    def test_el_script_de_captura_usa_esta_misma_guarda(self):
        from tests.fixtures import capturar_unidad_5

        assert capturar_unidad_5.revisar is guarda_persona_fisica.revisar

    def test_la_guarda_usa_el_predicado_de_mascara_del_proyecto(self):
        """Y **el ancho**, no el estrecho. `boe_agent.dominio.mascara` existe
        porque este predicado llegó a estar escrito tres veces y una
        `CHECK` se ensanchó sin que Python se moviera con ella."""
        assert guarda_persona_fisica.contiene_mascara is contiene_mascara

    def test_la_guarda_usa_el_predicado_de_nif_del_proyecto(self):
        assert (
            guarda_persona_fisica.tiene_forma_de_persona_fisica
            is tiene_forma_de_persona_fisica
        )


class TestLaGuardaDeFixturasEsMasAnchaAProposito:
    """**Integración, I-3: la discrepancia entre ramas, nombrada como
    decisión en vez de sobrevivir como accidente.**

    El corte 2 pregunta dos cosas: `tiene_forma_de_persona_fisica(nif)`
    **o** `nif[0] in PREFIJOS_NIF_PERSONA_FISICA`. El comentario que las
    une decía que el día que `boe_agent.dominio.nif` se ensanchara a K/L/M *«la
    primera condición absorberá a la segunda»*. **Ese día llegó y la
    absorción no fue completa**, y conviene que esté fijado y no
    descubierto por accidente dentro de un año:

    - `boe_agent.dominio.nif` sigue al RGAT: un `K`/`L`/`M` tiene siete
      caracteres alfanuméricos y un carácter de verificación
      **alfabético**. `K12345678` no lo cumple, así que el predicado dice
      `False`;
    - la guarda mira sólo el prefijo, así que dice *sospechoso*.

    Los tres valores de abajo son alcanzables: `extraer_nif` los publica,
    porque `[A-HJ-NP-SUVW]` incluye el tramo `J-N` (lo comprueba
    `tests/dominio/test_nif.py::TestUnKLMMalformadoNoPasaPorOrganizacion::test_extraer_nif_los_produce_de_verdad`).

    **La diferencia es deliberada y va en la dirección segura.** Esta
    guarda decide qué se **comitea a git**, y ahí la regla es «en la duda,
    persona»: un fichero en git es persistencia aparte, y la decisión O1
    del propietario es sobre la base de datos, no sobre el repositorio
    (`_constraints.md` 1). Una cadena malformada con prefijo de persona
    física se revisa a ojo antes de comitearla; el predicado de `src/`, en
    cambio, responde sobre la **forma** y no sobre la sospecha.

    Lo que este test impide es que la diferencia vuelva a ser invisible:
    si alguien ensancha el predicado a estos valores, o estrecha la
    guarda, aquí se entera."""

    #: Los tres valores exactos que la re-revisión de la tarea 1 midió
    #: como punto de discrepancia entre `construccion/unidad-5` y
    #: `u5/fixturas`: prefijo de persona física, control **numérico**.
    MALFORMADOS = ("K12345678", "L00000000", "M99999999")

    @pytest.mark.parametrize("nif", MALFORMADOS)
    def test_el_predicado_de_src_dice_que_no_y_la_guarda_dice_que_si(self, nif):
        assert tiene_forma_de_persona_fisica(nif) is False
        registro = {"id": 1, "beneficiario": f"{nif} NOMBRE FABRICADO APELLIDO"}
        assert guarda_persona_fisica.revisar([registro]) != []


class TestLosTresCortes:
    """Que la guarda comprueba algo, antes de creerle un «cero sospechas».

    «4.844 registros revisados, cero sospechas» tiene exactamente la forma
    de una guarda vacua, así que cada corte se ejercita con un registro
    **fabricado** — ninguno es el dato de nadie — y con la fixture vieja
    como columna de control.
    """

    def test_corte_1_mascara_en_cualquier_posicion_no_solo_al_principio(self):
        """El agujero que tenía la primera versión: un NIF válido delante y
        la máscara detrás. El corte 2 ve un CIF y lo aprueba; el corte 3 ni
        se ejecuta porque el registro tiene NIF. Y esa fila, además, es
        inescribible en L1 y **también** en cuarentena
        (`beneficiario_raw NOT LIKE '%*%'`), así que la fixture rompería a
        quien la usara."""
        registro = {"id": 1, "beneficiario": "B12345674 ***1234* NOMBRE FABRICADO"}
        assert [s.corte for s in guarda_persona_fisica.revisar([registro])] == [
            "mascara"
        ]

    @pytest.mark.parametrize(
        "nif",
        ["12345678Z", "X1234567L", "K1234567A", "L1234567A", "M1234567A"],
    )
    def test_corte_2_dni_nie_y_tambien_k_l_y_m(self, nif):
        """`K`, `L` y `M` las asigna la AEAT a **personas físicas** (K:
        español menor de 14 años; L: español residente en el extranjero;
        M: extranjero sin NIE), y la expresión de CIF del proyecto
        (`[A-HJ-NP-SUVW][0-9]{7}[0-9A-J]`) las acepta como si fueran
        organizaciones.

        **Se afirma la propiedad —el registro es sospechoso—, no qué rama
        la vio.** La versión anterior afirmaba la etiqueta (`"nif K"`), y
        eso convertía este test en un bloqueo para la tarea que ensanche
        `boe_agent.dominio.nif.tiene_forma_de_persona_fisica` a K/L/M: ese día la
        rama que dispara cambia, la etiqueta también, y tres tests se
        ponían rojos sin que nada se hubiera roto. La misma regla escrita
        en dos sitios no puede tener un test que afirme cuál de los dos la
        aplicó."""
        registro = {"id": 1, "beneficiario": f"{nif} NOMBRE FABRICADO APELLIDO"}
        assert guarda_persona_fisica.revisar([registro]) != []

    def test_corte_2_cubre_k_l_m_tambien_con_control_fuera_de_a_j(self):
        """Un `K`/`L`/`M` cuyo carácter de control cae fuera de `[0-9A-J]`
        no empareja la expresión de CIF, así que `extraer_nif` da `None` y
        el registro cae al corte 3 — que también lo marca. Entre los dos
        cortes no queda ninguna cuota que se escape, y esto lo fija."""
        registro = {"id": 1, "beneficiario": "M1234567X NOMBREA NOMBREB"}
        assert guarda_persona_fisica.revisar([registro]) != []

    def test_corte_3_sin_nif_sin_adjudicar_es_sospecha_mire_el_nombre_o_no(self):
        """El valor por defecto de un registro sin NIF es **fabricar**.
        Ningún nombre lo saca de ahí: los cuatro de abajo son nombres de
        organización perfectamente convincentes —dos de ellos con la forma
        que las versiones heurísticas conservaban— y los cuatro son
        sospecha, porque su `idPersona` no está adjudicado."""
        for nombre in (
            "FUNDACION INVENTADA DE PRUEBA",
            "ASOCIACION INVENTADA E.V.",
            "SCHULENBERG NOMBREA NOMBREB SCHULENBERG",
            "CENTRENO NOMBREA GOVERNALES",
        ):
            registro = {
                "id": 1,
                "idPersona": 999999999,
                "beneficiario": f"0000123456 {nombre}",
            }
            assert [s.corte for s in guarda_persona_fisica.revisar([registro])] == [
                "sin revisar"
            ], nombre

    @pytest.mark.parametrize("beneficiario", ["", "   ", "\t \n"])
    def test_corte_3_no_revienta_con_un_beneficiario_degenerado(self, beneficiario):
        """Un `beneficiario` vacío o de sólo espacios bajo un `idPersona`
        adjudicado lanzaba `IndexError` — el mismo que
        `boe_agent.dominio.nif.extraer_nif` documenta haber dejado de lanzar a
        propósito, reaparecido una capa por encima, en el código que
        vigila.

        Lo que lo hacía grave no era el registro: la excepción subía por
        encima de `capturar_unidad_5._guarda`, se llevaba el mensaje
        «ABORTADO sin escribir nada … NO BAJES LA GUARDA» y abortaba el
        barrido, así que **un solo registro degenerado ocultaba todas las
        demás sospechas**."""
        idp = next(iter(guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS))
        registro = {"id": 1, "idPersona": idp, "beneficiario": beneficiario}
        assert [s.corte for s in guarda_persona_fisica.revisar([registro])] == [
            "cambio de beneficiario"
        ]

    def test_un_registro_degenerado_no_oculta_las_demas_sospechas(self):
        """El barrido termina y las devuelve todas."""
        idp = next(iter(guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS))
        registros = [
            {"id": 1, "idPersona": idp, "beneficiario": "   "},
            {"id": 2, "idPersona": 999999999, "beneficiario": "0000123456 LO QUE SEA"},
            {"id": 3, "beneficiario": "12345678Z NOMBREA NOMBREB"},
        ]
        assert [s.id_registro for s in guarda_persona_fisica.revisar(registros)] == [
            1,
            2,
            3,
        ]

    def test_corte_3_una_adjudicacion_no_se_hereda_si_cambia_el_beneficiario(self):
        """La adjudicación está anclada al primer token que se revisó. Si
        BDNS pone otro beneficiario bajo el mismo `idPersona`, lo que se
        revisó ya no describe lo que hay."""
        registros = cargar(F3)["registros"]
        real = next(
            r
            for r in registros
            if r["idPersona"] in guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS
            and extraer_nif(r["beneficiario"]) is None
        )
        assert guarda_persona_fisica.revisar([real]) == []
        # Mismo idPersona y mismo identificador; sólo cambia el nombre.
        cambiado = dict(real, beneficiario=f"{real['beneficiario'].split()[0]} OTRA COSA")
        assert [s.corte for s in guarda_persona_fisica.revisar([cambiado])] == [
            "cambio de beneficiario"
        ]

    def test_un_registro_fabricado_y_declarado_pasa_la_guarda(self):
        """**La tercera casilla, ejercitada.**

        `ENTIDADES_SIN_NIF_FABRICADAS` está vacía hoy, así que sin este
        test su rama de `revisar` es código muerto: se puede borrar entera
        y la suite sigue verde — comprobado por mutación. Y un mecanismo
        que sólo se ejercita el día que hace falta es una promesa, que es
        justo lo que este fichero existe para no tener.

        Aquí se inyecta una entidad fabricada y se comprueba el camino
        entero: con la declaración el registro pasa; sin ella es `sin
        revisar`. El registro es inventado y no es el dato de nadie."""
        beneficiario = "900000001 PERSONA SINTETICA 001"
        registro = {"id": 900000001, "idPersona": 900000001,
                    "beneficiario": beneficiario}
        # Sin declarar: sospecha.
        assert [s.corte for s in guarda_persona_fisica.revisar([registro])] == [
            "sin revisar"
        ]
        declarada = {
            900000001: (
                "900000001",
                guarda_persona_fisica.huella_beneficiario(beneficiario),
                "persona fisica extranjera sin mascara, id de 12 digitos",
            )
        }
        original = guarda_persona_fisica.ENTIDADES_SIN_NIF_FABRICADAS
        guarda_persona_fisica.ENTIDADES_SIN_NIF_FABRICADAS = declarada
        try:
            # Declarada: pasa, y la red de seguridad no la toca aunque su
            # nombre fabricado tenga cualquier forma.
            assert guarda_persona_fisica.revisar([registro]) == []
            con_forma_de_persona = dict(
                registro, beneficiario="900000001 SINTETICA NOMBREA SINTETICA"
            )
            assert [
                s.corte
                for s in guarda_persona_fisica.revisar([con_forma_de_persona])
            ] == ["cambio de beneficiario"]
        finally:
            guarda_persona_fisica.ENTIDADES_SIN_NIF_FABRICADAS = original

    def test_la_red_de_seguridad_solo_puede_anadir(self):
        """`tiene_forma_de_nombre_de_persona` es red de seguridad: marca
        una entidad **ya adjudicada** cuyo nombre haya pasado a tener forma
        de persona. Nunca conserva nada — no hay ningún camino en `revisar`
        en el que un `False` suyo salve a un registro."""
        # Se adjudica a propósito una cadena con forma de persona, para
        # que la red sea lo único que pueda verla: el ancla de huella ya
        # cuadra, así que si la red no dispara, el registro pasa.
        beneficiario = "000000000009 ZORRALDE NOMBREA ZORRALDE"
        curada = dict(guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS)
        curada[999999999] = (
            "000000000009",
            guarda_persona_fisica.huella_beneficiario(beneficiario),
            "adjudicación fabricada para esta prueba",
        )
        registro = {"id": 1, "idPersona": 999999999, "beneficiario": beneficiario}
        original = guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS
        guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS = curada
        try:
            assert [s.corte for s in guarda_persona_fisica.revisar([registro])] == [
                "forma de nombre"
            ]
        finally:
            guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS = original

    def test_las_iniciales_ya_no_fabrican_una_forma_juridica(self):
        """La ronda 1 unía secuencias de tokens de una letra para que
        `E.V.` y `E. V` dieran las dos la sigla `EV` — y con ello convertía
        las iniciales de un nombre de persona en una forma jurídica. Ese
        código existía sólo para **conservar**, y conservar es ahora
        trabajo de la lista curada, así que se ha ido entero."""
        assert not hasattr(guarda_persona_fisica, "senal_de_forma_juridica")
        assert guarda_persona_fisica.tokens_largos("ZORRALDE NOMBREA E. V.") == [
            "ZORRALDE",
            "NOMBREA",
        ]

    def test_la_guarda_detecta_la_fixture_vieja(self):
        """Columna de control: sobre `concesiones_2026-09-03.json`, cuyos
        309 registros fabricados llevan la máscara **a propósito**, la
        guarda tiene que señalar exactamente 309. Un «cero sospechas» sobre
        las tres nuevas sólo significa algo si el método encuentra lo que
        hay cuando lo hay."""
        sospechas = guarda_persona_fisica.revisar(cargar(FIXTURE_VIEJA)["registros"])
        assert Counter(s.corte for s in sospechas) == {"mascara": 309}


class TestNingunaPersonaFisica:
    """La restricción vinculante del propietario, en la mitad que gobierna
    este directorio y que **no tiene excepciones**: en git no entra ninguna
    persona física, de ninguna de las dos fuentes, y un fichero versionado
    en git es persistencia.

    La otra mitad --*ni en ninguna capa, ni en la cruda*-- es sólo de BDNS
    desde la unidad 7: el BOE no filtra en el borde y conserva a todos sus
    adjudicatarios en `l0_documentos` (`05-scope-rules.md`). La decisión
    D7-7 extiende a las fixturas del BOE la misma sustitución que estos
    tests comprueban aquí, así que este criterio es el ancho de los dos.
    """

    @pytest.mark.parametrize("nombre", TODAS)
    def test_los_tres_cortes_no_senalan_ningun_registro(self, nombre):
        doc = cargar(nombre)
        assert guarda_persona_fisica.revisar(doc["registros"]) == []

    @pytest.mark.parametrize("nombre", TODAS)
    def test_cada_fichero_dice_con_que_se_reconstruye(self, nombre):
        """Una fixtura sin procedencia reproducible es un número mágico con
        formato JSON.

        Se compara **la ruta declarada entera**, resuelta desde la raíz del
        repositorio, no su `basename`: comparando sólo el nombre del
        fichero, `"sitio/que/no/existe/capturar_unidad_5.py"` pasaba, y
        este test existe precisamente para que la procedencia no sea
        prosa."""
        doc = cargar(nombre)
        raiz = FIXTURES.parent.parent
        declarado = (raiz / doc["reconstruible_con"]).resolve()
        assert declarado.exists()
        assert declarado == (FIXTURES / "capturar_unidad_5.py").resolve()


class TestListaCurada:
    """La adjudicación escrita describe exactamente la población que hay.

    `ENTIDADES_SIN_NIF_REVISADAS` es lo que sustituye a la heurística que
    decidía por el nombre. Si se desincroniza de la fixtura —una entrada
    que sobra, una que falta, una justificación en blanco— deja de ser una
    adjudicación y pasa a ser una lista de permisos sin auditar, que es
    peor que la heurística porque no se nota.
    """

    def _registros_sin_nif(self) -> list[dict]:
        return [
            r
            for r in cargar(F3)["registros"]
            if extraer_nif(r["beneficiario"]) is None
        ]

    def _adjudicadas(self) -> dict:
        """Las dos casillas juntas. Un registro sin NIF tiene que estar en
        una de las dos."""
        return {
            **guarda_persona_fisica.ENTIDADES_SIN_NIF_REVISADAS,
            **guarda_persona_fisica.ENTIDADES_SIN_NIF_FABRICADAS,
        }

    def test_cubre_exactamente_las_entidades_sin_nif_del_fichero(self):
        """Ni una de más ni una de menos. Una entrada de más es un permiso
        para algo que no está en la fixtura y que nadie volverá a mirar."""
        sin_nif = {r["idPersona"] for r in self._registros_sin_nif()}
        assert set(self._adjudicadas()) == sin_nif
        assert len(self._adjudicadas()) == F3_ENTIDADES_SIN_NIF

    def test_cada_registro_esta_anclado_uno_a_uno_no_por_grupo(self):
        """**Registro a registro, no `{idPersona: …}`.** La versión
        anterior construía comprensiones indexadas por `idPersona`, y con
        114 registros bajo un mismo `idPersona` ganaba el último: mutar uno
        intermedio dejaba este test verde. La guarda nunca tuvo ese
        problema —recorre registro a registro— pero el cinturón sí se había
        aflojado, y el día que BDNS publique dos grafías bajo un
        `idPersona` este test diría que todo cuadra."""
        adjudicadas = self._adjudicadas()
        descuadres = [
            r["id"]
            for r in self._registros_sin_nif()
            if adjudicadas[r["idPersona"]][:2]
            != (
                r["beneficiario"].split()[0],
                guarda_persona_fisica.huella_beneficiario(r["beneficiario"]),
            )
        ]
        assert descuadres == []

    def test_cada_entrada_lleva_su_justificacion(self):
        """La forma jurídica observada (o, en un fabricado, qué sustituye):
        es lo que hace auditable la decisión sin persistir el nombre de
        nadie."""
        assert guarda_persona_fisica.revisar_listas() == []

    def test_los_registros_de_entidades_fabricadas_estan_declarados(self):
        """Coherencia entre la casilla de fabricados y la cabecera: todo
        registro cuya entidad esté declarada fabricada cuenta como
        sintético. Hoy es 0 == 0, y no es vacuo: pasar una entidad de
        `ENTIDADES_SIN_NIF_REVISADAS` a `ENTIDADES_SIN_NIF_FABRICADAS` tal
        cual --declarar fabricada una organización real-- deja verde todo
        lo demás (la unión de las dos casillas no cambia, la guarda la deja
        pasar, `revisar_listas` no ve solape) y pone rojo esto.

        *2026-10-13:* se quitaron sus dos vecinos. «Las dos casillas son
        disjuntas» ya lo comprueba `revisar_listas`, arriba. «Hoy no hay
        ningún registro fabricado» afirmaba la cabecera de F3, que fija
        `TestLaCapturaEstaCongelada`, y que la casilla de fabricados
        estuviera vacía: una entrada nueva o la pone roja este test (si F3
        trae registros suyos) o `test_cubre_exactamente_…` (si no)."""
        fabricadas = guarda_persona_fisica.ENTIDADES_SIN_NIF_FABRICADAS
        doc = cargar(F3)
        de_entidades_fabricadas = [
            r for r in doc["registros"] if r.get("idPersona") in fabricadas
        ]
        assert len(de_entidades_fabricadas) <= doc["registros_sinteticos"]

    def test_las_31_entidades_de_hoy_no_disparan_la_red_de_seguridad(self):
        """**Esto es un hecho sobre la población de hoy, no una exigencia
        sobre la red.**

        La versión anterior de este test se llamaba «ninguna entidad curada
        dispara la red» y afirmaba justamente eso: que una entrada curada
        *no puede* hacerla saltar. Eso convierte la curación en infalible
        por decreto y presiona en la dirección exacta que no queremos —
        quien intente ensanchar la red para que vea una adjudicación
        equivocada se encontraría este test en rojo y lo más probable es
        que desistiera de ensancharla.

        Lo que se fija aquí es que **las 31 de hoy** no la disparan, con sus
        `id`. Si mañana alguien cura mal y la red grita, este test seguirá
        hablando de las 31 de hoy y el rojo llegará por donde tiene que
        llegar: mirando la entidad nueva, no estrechando la red."""
        registros = cargar(F3)["registros"]
        disparan = [
            r["id"]
            for r in registros
            if extraer_nif(r["beneficiario"]) is None
            and guarda_persona_fisica.tiene_forma_de_nombre_de_persona(
                guarda_persona_fisica.nombre_sin_identificador(r["beneficiario"])
            )
        ]
        assert disparan == []

    def test_la_red_de_seguridad_no_ve_la_forma_espanola_corriente(self):
        """El límite de la red, fijado para que nadie se apoye en ella.

        `APELLIDO1 NOMBRE APELLIDO2` —dos apellidos distintos, la forma
        española, portuguesa y latinoamericana corriente— **no repite
        ningún token**, así que la red no la ve. La defensa contra una
        adjudicación equivocada es la revisión, no el código. Nombres
        fabricados."""
        assert not guarda_persona_fisica.tiene_forma_de_nombre_de_persona(
            "CASTROVIEJA NOMBREA BERGUENDIA"
        )
        assert guarda_persona_fisica.tiene_forma_de_nombre_de_persona(
            "CASTROVIEJA NOMBREA CASTROVIEJA"
        )


class TestQ2866001G:
    """F1 — un NIF, muchas grafías, una sola entidad.

    El criterio de aceptación **no es el número 42**: son 42 grafías en la
    ventana 2026-YTD, 100 en 2025 y 133 en el corpus entero, así que 42 es
    propiedad de una ventana móvil y no de la entidad. Lo que se afirma
    aquí es la forma de la población. Que el fichero conserve sus 1.925
    registros, sus 133 grafías y la regla de adelgazamiento que declara lo
    fija su huella (`TestLaCapturaEstaCongelada`).
    """

    def test_una_sola_entidad_bajo_todas_esas_grafias(self):
        doc = cargar(F1)
        assert {primer_token(r) for r in doc["registros"]} == {F1_NIF}
        assert (
            len({r["idPersona"] for r in doc["registros"]})
            == doc["id_persona_distintos"]
            == 1
        )

    def test_la_grafia_mas_frecuente_no_queda_en_empate(self):
        """El adelgazamiento se eligió para que `nombre_preferido` por
        frecuencia siga teniendo un ganador estricto. Con un empate, la
        elección pasa a depender del orden de iteración y deja de estar
        determinada — y eso no se ve hasta comparar dos ejecuciones."""
        doc = cargar(F1)
        (_, primera), (_, segunda) = grafias(doc["registros"]).most_common(2)
        assert primera > segunda

    def test_los_registros_conservan_el_orden_de_la_respuesta(self):
        """«Subsecuencia de la respuesta, en su orden»: la API devuelve
        `fechaConcesion` descendente. Si el orden se rompiera, el
        adelgazamiento por paso habría dejado de conservar el span de
        fechas que la cabecera dice conservar."""
        fechas = [r["fechaConcesion"] for r in cargar(F1)["registros"]]
        assert fechas == sorted(fechas, reverse=True)


class TestUTE:
    """F2 — la bandera de UTE, con población real.

    Cero NIF con prefijo `U` en `concesiones_2026-09-03.json` sobre 291
    organizaciones. Las UTE son 5 de 29.413 organizaciones (0,017 %): un
    día no alcanza una.
    """

    def test_la_poblacion_de_utes_no_esta_vacia(self):
        """La afirmación que el día de la fixture vieja no puede hacer. Un
        test de la bandera sobre 291 organizaciones sin ninguna `U` pasaría
        con `es_ute` cableado a `False`."""
        utes = [
            r
            for r in cargar(F2)["registros"]
            if (nif := extraer_nif(r["beneficiario"])) and es_ute(nif)
        ]
        assert len(utes) == F2_REGISTROS

    def test_es_una_sola_ute_bajo_un_solo_nif(self):
        doc = cargar(F2)
        assert {primer_token(r) for r in doc["registros"]} == {F2_NIF}
        assert doc["forma_juridica"] == "U" == F2_NIF[0]
        assert (
            len({r["idPersona"] for r in doc["registros"]})
            == doc["id_persona_distintos"]
            == 1
        )


class TestCuotaDeNoAtribuidos:
    """F3 — la cuota de no atribuidos, computable y distinta de cero.

    En `concesiones_2026-09-03.json` es 0/291 = 0 % y lo seguirá siendo.
    Aquí es 144/2.739 = 5,257 %, y **el numerador y el denominador son los
    dos reales**: recortar cualquiera de los dos fabricaría precisamente la
    cifra que es el criterio.

    Que la cabecera cuadre consigo misma --2.739 + 20.507 = 23.246, y las
    páginas sumando eso mismo, para que nadie lea 2.739 como «el día
    entero»-- lo fija la huella del fichero (`TestLaCapturaEstaCongelada`).
    """

    def test_la_cuota_de_no_atribuidos_es_computable_y_no_es_cero(self):
        """La cuota se afirma **dos veces**, como todo lo demás: recontada
        sobre los registros y contra la que el fichero declara en
        `cuota_no_atribuidos`. Hasta la ronda de arreglo la cifra titular
        era la única que vivía sólo dentro del test, que es donde nadie que
        abra el JSON la ve."""
        doc = cargar(F3)
        sin_nif = [r for r in doc["registros"] if extraer_nif(r["beneficiario"]) is None]
        declarada = doc["cuota_no_atribuidos"]
        assert len(sin_nif) == doc["sin_nif_espanol"] == F3_SIN_NIF
        assert 0 < len(sin_nif) < len(doc["registros"])
        assert declarada["numerador"] == len(sin_nif)
        assert declarada["denominador"] == len(doc["registros"])
        # `_constraints.md` §6: ninguna cifra sin su denominador y sin el
        # nombre de su población. 199/291 y 505/600 son la misma medida
        # sobre poblaciones distintas, y una de las dos costó una decisión
        # equivocada.
        assert "organizaciones" in declarada["poblacion"]
        cuota = 100 * len(sin_nif) / doc["organizaciones"]
        assert round(cuota, 3) == declarada["porcentaje"] == F3_CUOTA_PCT

    def test_el_cubo_de_no_atribuidos_son_31_entidades_no_una(self):
        """`03-entidades.md` mandaba todos los registros sin clave a *una*
        entidad sintética por fuente. Medido y decidido en contra (PLAN
        O2): BDNS ya las separa por `idPersona`, 1:1 con el primer token, y
        fundirlas borraría que una sola se lleva 114 de las 144
        concesiones. Con una entidad sintética, esto daría 1."""
        doc = cargar(F3)
        sin_nif = [r for r in doc["registros"] if extraer_nif(r["beneficiario"]) is None]
        ids = {r["idPersona"] for r in sin_nif}
        tokens = {primer_token(r) for r in sin_nif}
        assert len(ids) == doc["sin_nif_id_persona_distintos"] == F3_ENTIDADES_SIN_NIF
        assert len(tokens) == doc["sin_nif_primeros_tokens_distintos"] == len(ids)

    def test_el_dia_trae_ademas_utes_naturales(self):
        """Segundo sitio donde la bandera de UTE puede ponerse roja, y éste
        dentro de un día realista en vez de una consulta por NIF."""
        doc = cargar(F3)
        utes = [
            r
            for r in doc["registros"]
            if (nif := extraer_nif(r["beneficiario"])) and es_ute(nif)
        ]
        assert len(utes) == doc["utes"] == F3_UTES
        assert utes != []


# ---------------------------------------------------------------------------
# P4: el conjunto etiquetado de la ruta de concesión (`datos/`)
# ---------------------------------------------------------------------------

RUTA_ETIQUETAS = FIXTURES.parents[1] / "src" / "boe_agent" / "datos" / "ruta_concesion_etiquetas.csv"

#: Títulos que el patrón de honorífico marca y que se revisaron el 2026-09-23:
#: ninguno nombra a un beneficiario persona física. `1024482` es una
#: residencia con epónimo, como cualquier institución que lleva el nombre de
#: una persona. `188607` (`R.D.`, Real Decreto) estuvo aquí hasta que el
#: patrón dejó de aceptar un punto delante de `D.`.
HONORIFICOS_REVISADOS = {1024482}


def test_ningun_titulo_de_la_muestra_p4_nombra_a_una_persona_sin_revisar():
    from boe_agent.dominio.ruta_concesion import cargar_etiquetas
    from tests.fixtures.muestrear_ruta_concesion import senalar_honorificos

    filas = [(e.id_convocatoria, e.nivel1, e.convocatoria) for e in cargar_etiquetas(ruta=RUTA_ETIQUETAS)]
    marcados = {f[0] for f in senalar_honorificos(filas)}
    # Control positivo: el patrón sí marca algo en la muestra real.
    assert marcados, "el patrón no marca nada: o la muestra cambió o el patrón se rompió"
    assert marcados == HONORIFICOS_REVISADOS, marcados - HONORIFICOS_REVISADOS


# ---------------------------------------------------------------------------
# P5: el conjunto de prueba, sorteado y sin etiquetar (`datos/`)
# ---------------------------------------------------------------------------

RUTA_PRUEBA = FIXTURES.parents[1] / "src" / "boe_agent" / "datos" / "ruta_concesion_prueba.csv"

#: Títulos del conjunto de prueba que el patrón de honorífico marca, revisados el
#: 2026-09-25 (P5, tarea 1): ninguno -- el sorteo no imprimió ninguna línea
#: `honorífico:` en ninguna de las dos ejecuciones.
HONORIFICOS_REVISADOS_PRUEBA: set[int] = set()


def test_la_prueba_p5_no_comparte_ninguna_convocatoria_con_desarrollo():
    from boe_agent.dominio.ruta_concesion import cargar_etiquetas, cargar_prueba

    desarrollo = {e.id_convocatoria for e in cargar_etiquetas(ruta=RUTA_ETIQUETAS)}
    prueba = {e.id_convocatoria for e in cargar_prueba(ruta=RUTA_PRUEBA)}
    assert len(desarrollo) == 200 and len(prueba) == 174
    assert not desarrollo & prueba


def test_ningun_titulo_de_la_prueba_p5_nombra_a_una_persona_sin_revisar():
    from boe_agent.dominio.ruta_concesion import cargar_prueba
    from tests.fixtures.muestrear_ruta_concesion import senalar_honorificos

    filas = [(e.id_convocatoria, e.nivel1, e.convocatoria) for e in cargar_prueba(ruta=RUTA_PRUEBA)]
    marcados = {f[0] for f in senalar_honorificos(filas)}
    assert marcados == HONORIFICOS_REVISADOS_PRUEBA, marcados ^ HONORIFICOS_REVISADOS_PRUEBA
