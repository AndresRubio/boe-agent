"""Lo que se comiteó del BOE, comprobado sobre lo escrito.

Espejo de `test_poblaciones.py`, que hace lo mismo con las fixturas de BDNS:
`capturar_unidad_7.py` aplica la sustitución **antes** de escribir, y este
fichero la comprueba **después**, sobre los bytes que están en git. Los dos
importan `sustitucion_boe` del mismo sitio, así que no hay dos definiciones
de qué se sustituye.

La comprobación tiene que ser sobre lo escrito y no sobre la función: una
captura se puede hacer con una versión del script y comitear con otra, y lo
que protege al repositorio es lo que hay en el árbol, no lo que el script
hacía el día que corrió.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pytest

from boe_agent.dominio.mascara import contiene_mascara
from tests.fixtures.sustitucion_boe import (
    PATRON_ENCABEZADO_ADJUDICATARIOS,
    PATRON_NOMBRE,
    TRATAMIENTOS,
    Sustituidor,
    _bloque_tras,
    _entidad,
)

FIXTURA = Path(__file__).parent / "boe"
#: Los del día capturado **y** el de regresión de la unidad 8. El segundo se
#: añadió el 2026-09-17 en su propia carpeta para no mover las cuentas que los
#: escenarios de la unidad 7 afirman (47), y la guarda tiene que alcanzarlo
#: igual: una fixtura sin vigilar es exactamente por donde entra una persona.
ANUNCIOS = sorted((FIXTURA / "anuncios").glob("*.xml")) + sorted(
    (FIXTURA / "regresion").glob("*.xml")
)
SUMARIOS = sorted(FIXTURA.glob("sumario-*.json"))

#: Los apellidos del generador. Un nombre que lleve uno de éstos está
#: fabricado; cualquier otro es de alguien.
MARCAS_FABRICADO = (
    "Fabricad", "Sintétic", "Supuest", "Figurad", "Ficticio",
    "Inventad", "Simulad", "Postiz", "Aparent", "Nominal",
)

#: Un DNI (8 dígitos + letra) o un NIE identifican a una persona física.
#: Un CIF empieza por letra. La distinción es la que `05-scope-rules.md`
#: dice que **no** se puede hacer desde un NIF enmascarado -- por eso la
#: sustitución no clasifica-- pero sí se puede desde uno sin enmascarar, y
#: aquí sirve para comprobar que ninguno llegó entero.
DNI = re.compile(r"^\s*\d{8}-?[A-Za-z]\s*\.?\s*$")
NIE = re.compile(r"^\s*[XYZxyz]\d{7}-?[A-Za-z]\s*\.?\s*$")

TRATO = re.compile(
    rf"\b(?:{TRATAMIENTOS})\s+([A-ZÁÉÍÓÚÑ][\w áéíóúñÁÉÍÓÚÑ'’-]{{2,60}})"
)


#: Un adjudicatario: de su `Nombre:` al del siguiente, o al final.
PATRON_ADJUDICATARIO = re.compile(r"<dt>[^<]*Nombre:(?:(?!<dt>[^<]*Nombre:).)*", re.DOTALL)
DOMICILIO_FABRICADO = re.compile(
    r"(?:Calle Fabricada|Localidad Fabricada) \d+\.|000\d\d\.")


def _pares_de_domicilio(xml: str) -> list[tuple[str, str]]:
    return re.findall(
        r"<dt>[^<]*(Dirección|Localidad|Código postal):\s*</dt>\s*<dd>([^<]*)</dd>", xml)


def _pares(xml: str) -> list[tuple[str, str]]:
    return re.findall(r"<dt>([^<]*)</dt>\s*<dd>([^<]*)</dd>", xml)


def _nombres_de_adjudicatario(xml: str) -> list[str]:
    nombres = []
    for m in PATRON_ENCABEZADO_ADJUDICATARIOS.finditer(xml):
        bloque = xml[m.end() : _bloque_tras(xml, m.end())]
        nombres += [n.group(2).strip() for n in PATRON_NOMBRE.finditer(bloque)]
    return nombres


def _esta_fabricado(nombre: str) -> bool:
    return any(marca in nombre for marca in MARCAS_FABRICADO)


class TestLaFixturaEsLoQueDiceSer:
    def test_hay_anuncios_y_sumarios(self):
        # Sin esto, todos los demás tests de este fichero pasan sobre cero
        # ficheros: es el control positivo de la clase entera.
        # 47 de la captura + 2 de S9c (2696 y 1075, 2026-10-01) + 1 de S9d
        # (385, 2026-10-01) + 1 de regresión
        assert len(ANUNCIOS) == 51
        assert len(SUMARIOS) == 2

    @pytest.mark.parametrize("ruta", ANUNCIOS, ids=lambda p: p.stem)
    def test_cada_anuncio_sigue_siendo_un_documento(self, ruta: Path):
        # La sustitución reescribe dentro del XML. Si rompiera la forma, la
        # fixtura probaría el parser contra algo que la fuente nunca manda.
        assert ET.fromstring(ruta.read_text(encoding="utf-8")).tag == "documento"

    @pytest.mark.parametrize("ruta", SUMARIOS, ids=lambda p: p.stem)
    def test_cada_sumario_sigue_siendo_json_con_su_sumario(self, ruta: Path):
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        assert "sumario" in datos["data"]


class TestNingunaPersonaFisicaLlegoAGit:
    """La D7-7, comprobada sobre el árbol y no sobre el script."""

    def test_ningun_nombre_tras_un_tratamiento_es_de_alguien(self):
        crudos = []
        for ruta in ANUNCIOS + SUMARIOS:
            for m in TRATO.finditer(ruta.read_text(encoding="utf-8")):
                if not _esta_fabricado(m.group(1)):
                    crudos.append((ruta.name, m.group(0)[:40]))
        assert crudos == [], f"nombres sin fabricar tras un tratamiento: {crudos[:5]}"

    def test_ningun_adjudicatario_es_de_alguien(self):
        crudos = [
            (ruta.name, n)
            for ruta in ANUNCIOS
            for n in _nombres_de_adjudicatario(ruta.read_text(encoding="utf-8"))
            if not _esta_fabricado(n)
        ]
        assert crudos == [], f"adjudicatarios sin fabricar: {crudos[:5]}"

    def test_hay_adjudicatarios_que_comprobar(self):
        # Control positivo del test de arriba: sin él, un patrón que dejara
        # de casar lo pondría verde por no encontrar nada que mirar.
        total = sum(
            len(_nombres_de_adjudicatario(r.read_text(encoding="utf-8")))
            for r in ANUNCIOS
        )
        # 30 del día + 38 de S9c (35 de 2696, 3 de 1075) + 2 de S9d (385) + 1
        # del de regresión
        assert total == 71

    def test_ningun_nif_entero_tiene_forma_de_persona_fisica(self):
        personas = []
        for ruta in ANUNCIOS:
            for etiqueta, valor in _pares(ruta.read_text(encoding="utf-8")):
                if "fiscal" not in etiqueta.lower():
                    continue
                if DNI.match(valor) or NIE.match(valor):
                    personas.append((ruta.name, etiqueta.strip()))
        assert personas == [], f"NIF con forma de persona física: {personas[:5]}"

    def test_los_nif_enmascarados_se_conservan_tal_cual(self):
        """Lo que la fuente decidió no publicar entero, no se toca.

        *"Nunca desenmascarar, nunca reidentificar, nunca almacenar lo que la
        fuente decidió retener."* Y es un hallazgo por sí mismo: **el BOE
        enmascara NIF con la misma convención que BDNS**, cosa que ningún
        documento del proyecto decía antes del 2026-09-16. Aquí hay dos,
        sobre 54 NIF distintos.
        """
        enmascarados = [
            valor.strip()
            for ruta in ANUNCIOS
            for _, valor in _pares(ruta.read_text(encoding="utf-8"))
            if contiene_mascara(valor)
        ]
        assert len(enmascarados) == 4, enmascarados
        assert len(set(enmascarados)) == 2, enmascarados


    def test_el_domicilio_junto_a_un_nif_enmascarado_esta_fabricado(self):
        """El BOE enmascara el NIF de una persona física y publica entero su
        domicilio al lado: aquí, la calle, la localidad y el código postal."""
        domicilios = [
            (ruta.name, campo, DOMICILIO_FABRICADO.fullmatch(valor) is not None)
            for ruta in ANUNCIOS
            for adjudicatario in PATRON_ADJUDICATARIO.findall(ruta.read_text(encoding="utf-8"))
            if contiene_mascara(adjudicatario)
            for campo, valor in _pares_de_domicilio(adjudicatario)
        ]
        # Los cuatro adjudicatarios de `test_los_nif_enmascarados_...`, a tres campos.
        assert len(domicilios) == 12
        # El fallo nombra el fichero y el campo, nunca el valor.
        assert [(nombre, campo) for nombre, campo, fabricado in domicilios if not fabricado] == []


def _adjudicatario(nif: str, calle: str) -> str:
    return (f"<dt>12.1) Nombre: </dt><dd>X.</dd><dt>Número de identificación fiscal: </dt>"
            f"<dd>{nif}.</dd><dt>12.3) Dirección: </dt><dd>{calle}.</dd>"
            f"<dt>12.4) Localidad: </dt><dd>Sitio.</dd>"
            f"<dt>12.6) Código postal: </dt><dd>28001.</dd><dt>12.7) País: </dt><dd>España.</dd>")


def _bloque(*adjudicatarios: str) -> str:
    return f"<dl><dt>12. Adjudicatarios: </dt><dd><dl>{''.join(adjudicatarios)}</dl></dd></dl>"


class TestElDomicilioDeUnaPersonaSeFabrica:
    def test_solo_el_que_va_con_un_nif_enmascarado(self):
        empresa = _adjudicatario("A08435356", "Calle de la Empresa, 3")
        persona = _adjudicatario("****6603*", "Calle Real, 1, 2º B")
        salida = Sustituidor().en_domicilios(_bloque(empresa, persona))
        assert "Calle de la Empresa, 3." in salida
        assert "Calle Real" not in salida
        assert salida.count("Sitio.") == 1 and salida.count("28001.") == 1
        # Ni el NIF ni el país se tocan.
        assert "****6603*." in salida and salida.count("España.") == 2

    def test_el_mismo_domicilio_da_el_mismo_y_otro_da_otro(self):
        s = Sustituidor()
        uno, igual, otro = (
            s.en_domicilios(_bloque(_adjudicatario("****6603*", calle)))
            for calle in ("Calle Real, 1", "Calle Real, 1", "Calle Nueva, 2"))
        assert uno == igual != otro

    def test_un_anuncio_entero_pasa_por_ahi(self):
        salida = Sustituidor().en_anuncio(_bloque(_adjudicatario("****6603*", "Calle Real, 1")))
        assert "Calle Real" not in salida


class TestLaSustitucionNoFundeIdentidades:
    """Dos originales distintos no pueden acabar en un mismo sustituto.

    La primera captura repartía de una lista de seis y metió **28
    adjudicatarios distintos en 6 nombres**: la fixtura decía que la misma
    empresa se llevó siete contratos ese día. Sustituir una identidad es el
    objetivo; fundir varias es fabricar un hecho sobre la fuente, que es
    justo lo que este repositorio existe para no publicar.
    """

    def test_el_generador_no_repite_en_un_rango_mayor_que_la_captura(self):
        s = Sustituidor()
        entidades = {s.entidad("adjudicatario", f"e-{i}") for i in range(200)}
        personas = {s.persona("firma", f"p-{i}") for i in range(90)}
        assert len(entidades) == 200
        assert len(personas) == 90

    def test_el_generador_levanta_si_alguna_vez_repitiera(self):
        """El mecanismo, no sólo el rango.

        Hay que inyectar **el valor que el generador va a producir a
        continuación**, y ese índice depende de cuántas entidades haya ya:
        inyectar una entrada mueve el contador, así que plantar el valor del
        índice 0 hace que el generador lo salte en vez de chocar con él. La
        primera versión de este test plantaba justo ése y no levantaba nada
        en 300 vueltas -- un test que habría dado por comprobada una guarda
        que nunca se ejecutó.
        """
        s = Sustituidor()
        s.entidad("adjudicatario", "uno")
        # Tras la inyección habrá 2 entidades, así que la siguiente es la 2.
        s.asignados[("entidad", "huella-plantada")] = _entidad(2)
        with pytest.raises(RuntimeError, match="dos identidades distintas"):
            s.entidad("adjudicatario", "la-que-choca")

    def test_lo_comiteado_conserva_las_repeticiones_reales(self):
        """Un nombre repetido en la fixtura es un original repetido.

        No se comprueba que todos sean distintos --el mismo cargo firma
        varios anuncios del mismo órgano, y eso es cierto de la fuente-- sino
        que el número de distintos no se ha hundido.
        """
        firmas: Counter[str] = Counter()
        for ruta in ANUNCIOS:
            for m in re.finditer(
                r"<p[^>]*>[^<]*\.-\s*[^<]*?,\s*([^,<]+?)\.\s*</p>",
                ruta.read_text(encoding="utf-8"),
            ):
                firmas[m.group(1).strip()] += 1
        assert sum(firmas.values()) == 51
        # 31 firmantes distintos, medido. La captura fundida daba 10. El 32.º
        # es el de regresión, el 33.º y 34.º los de S9c y el 35.º el de S9d
        # (385), fabricados aparte de los ya comiteados para no fundir a nadie
        # con ellos.
        assert len(firmas) == 35
