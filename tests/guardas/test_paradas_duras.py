"""La lista cerrada de las paradas duras (diseño
`2026-11-11-unidad-t1-endurecimiento-design.md` §2.4, y §9, respuesta 3).

`ParadaDura` nombra los fallos que describen un bug nuestro. Quien corre sin
nadie mirando para su fuente ante una de ellas, así que la lista no crece ni
encoge sin que alguien lo decida: esta guarda importa todos los módulos de
`boe_agent`, reúne las subclases de `ParadaDura` y las compara con las once
escritas aquí. Una duodécima clase la pone en rojo hasta que alguien la añade a
`LAS_ONCE` a propósito.
"""

import importlib
import pkgutil

import boe_agent
from boe_agent.dominio.errores import ParadaDura

#: Las once, por módulo y nombre: las nueve de los cinco nombres del dueño
#: (`DimensionVacia` y `DimensionMenguada` existen tres veces cada una) más
#: `FilaIncoherente` y `DimensionIncoherente`, que el dueño añadió el
#: 2026-11-11.
LAS_ONCE = frozenset({
    "boe_agent.db.paginas_redactadas.PersonaFisicaEnL0",
    "boe_agent.db.paginas_redactadas.ContenidoAlterado",
    "boe_agent.parseo.concesiones.PersonaFisicaEnL1",
    "boe_agent.db.entidades.DimensionVacia",
    "boe_agent.db.entidades.DimensionMenguada",
    "boe_agent.db.entidades.DimensionIncoherente",
    "boe_agent.db.convocantes.DimensionVacia",
    "boe_agent.db.convocantes.DimensionMenguada",
    "boe_agent.db.organos.DimensionVacia",
    "boe_agent.db.organos.DimensionMenguada",
    "boe_agent.db.concesiones_versionadas.FilaIncoherente",
})


def _todos_los_modulos() -> list[str]:
    return [m.name for m in pkgutil.walk_packages(boe_agent.__path__, prefix="boe_agent.")]


def _subclases(clase: type) -> set[type]:
    directas = set(clase.__subclasses__())
    return directas.union(*(_subclases(hija) for hija in directas))


def test_el_recorrido_llega_a_los_paquetes_que_definen_paradas():
    """Control positivo: con la ruta mal puesta no se importaría nada y la
    comparación de abajo fallaría sin decir por qué."""
    assert {
        "boe_agent.db.organos",
        "boe_agent.parseo.concesiones",
        "boe_agent.comandos.cola",
    } <= set(_todos_los_modulos())


def test_las_paradas_duras_son_exactamente_las_once():
    for nombre in _todos_los_modulos():
        importlib.import_module(nombre)
    # Sólo las de `boe_agent`: una prueba puede definir una subclase suya, y
    # con pytest-xdist comparte proceso con ésta.
    encontradas = {
        f"{clase.__module__}.{clase.__qualname__}"
        for clase in _subclases(ParadaDura)
        if clase.__module__.startswith("boe_agent.")
    }
    assert encontradas == LAS_ONCE
