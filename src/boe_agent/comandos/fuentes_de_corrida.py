"""Lo que la corrida de la tubería sabe de cada fuente, en un registro
congelado por fuente: su libro, cómo se proyecta un día, dónde mira L0, qué
tabla cuenta la puerta, qué recomputa y cómo empiezan sus incoherentes.

Capa `comandos/`. No es un punto de entrada: lo leen `comandos/tuberia.py`,
`comandos/proyeccion_de_corrida.py`, `comandos/avisos_de_corrida.py` y
`comandos/lecturas_de_corrida.py`, y no importa a ninguno de los cuatro.

Por qué un registro: sin él, cada paso de la corrida repetía su propio
`if nombre == "bdns"` o su propio mapa por fuente, y una fuente nueva habría
tenido que encontrarlos todos. Aquí cada dato de una fuente está una vez.

Por qué los ejecutables van envueltos: un `lambda` lee la función de su
módulo al llamarla, no al importar este, así que una prueba que sustituye
`proyeccion.proyectar` o `db_organos.proyectar_organos` en su módulo sigue
viéndose desde la corrida.

Spec: `docs/superpowers/specs/2026-11-12-unidad-t2-tuberia-mac-design.md`
(§2.6, pasos 5, 8, 9 y 10, y la tabla de avisos).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Protocol

import psycopg

# Un módulo de `comandos/` importa aquí a dos comandos hermanos, como `cola`
# importa a los barridos: `AGENTS.md` prohíbe que alguien de DEBAJO importe
# `comandos/`. `proyeccion` y `proyeccion_boe` proyectan un día de cada libro.
from boe_agent.comandos import proyeccion, proyeccion_boe
from boe_agent.db import (
    concesiones_versionadas,
    contratos,
    documentos_integros,
    mermas,
    paginas_redactadas,
)
from boe_agent.db import convocantes as db_convocantes
from boe_agent.db import entidades as db_entidades
from boe_agent.db import organos as db_organos
from boe_agent.db import rutas as db_rutas


class Reparto(Protocol):
    """Lo que devuelve un recomputo: un `NamedTuple` con sus recuentos."""

    def _asdict(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class FuenteDeCorrida:
    """Una fuente tal como la ve la corrida.

    - `nombre`: como lo escriben la cola y `corrida_fuente.fuente`;
    - `libro`: como lo nombra el aviso `menguada:<libro>`;
    - `tabla_vigente`: la tabla versionada cuyas filas vigentes cuenta la
      puerta;
    - `cerradas_del_resumen`: el campo del resumen de una proyección con las
      filas vigentes que cerró a propósito (lápidas de BDNS, contratos
      retirados del BOE), que la puerta descuenta (diseño T2 §2.6, paso 10);
    - `prefijo_de_incoherentes`: el principio de las claves de los
      incoherentes que dejan sus recomputos;
    - `rebarrido_diario`: si su plan vuelve a pedir cada día los últimos días
      (BDNS, que registra concesiones con meses de retraso; diseño T2 §11,
      punto 3) en vez de reclamar su día abierto más antiguo (el BOE);
    - `proyectar`: proyecta `[desde, hasta]` de su libro y devuelve el resumen;
    - `ventanas_tocadas`: las ventanas de su L0 con algo guardado desde un
      instante;
    - `ventanas_por_reproyectar`: las que hay que volver a proyectar aunque su
      L0 no se haya movido (en BDNS, un 0 aceptado que caducó: diseño B6 §2.3);
    - `recomputos`: los recomputos de sus dimensiones, en orden, cada uno con
      el nombre de su paso."""

    nombre: str
    libro: str
    tabla_vigente: str
    cerradas_del_resumen: str
    prefijo_de_incoherentes: str
    rebarrido_diario: bool
    proyectar: Callable[[psycopg.Connection, date, date], dict]
    ventanas_tocadas: Callable[[psycopg.Connection, datetime], list[str]]
    ventanas_por_reproyectar: Callable[[psycopg.Connection], list[str]]
    recomputos: tuple[tuple[str, Callable[[psycopg.Connection], Reparto]], ...]


BDNS = FuenteDeCorrida(
    nombre="bdns",
    libro="concesiones",
    tabla_vigente=concesiones_versionadas.TABLA,
    cerradas_del_resumen="lapidas",
    prefijo_de_incoherentes="convocante_incoherente:",
    rebarrido_diario=True,
    proyectar=lambda conn, desde, hasta: proyeccion.proyectar(conn, desde, hasta),
    ventanas_tocadas=lambda conn, desde: paginas_redactadas.ventanas_tocadas(conn, desde=desde),
    ventanas_por_reproyectar=lambda conn: mermas.ventanas_con_cero_caducado(conn),
    recomputos=(
        ("entidades", lambda conn: db_entidades.proyectar_entidades(conn)),
        ("convocantes", lambda conn: db_convocantes.proyectar_convocantes(conn)),
        ("rutas", lambda conn: db_rutas.clasificar_rutas(conn)),
    ),
)

BOE = FuenteDeCorrida(
    nombre="boe",
    libro="contratos",
    tabla_vigente=contratos.TABLA,
    cerradas_del_resumen="retirados",
    prefijo_de_incoherentes="organo_incoherente:",
    rebarrido_diario=False,
    proyectar=lambda conn, desde, hasta: proyeccion_boe.proyectar(conn, desde, hasta),
    ventanas_tocadas=lambda conn, desde: documentos_integros.ventanas_tocadas(conn, desde=desde),
    ventanas_por_reproyectar=lambda conn: [],
    recomputos=(("organos", lambda conn: db_organos.proyectar_organos(conn)),),
)

#: Cada fuente por su nombre, en el orden en que la corrida las planea, las
#: llena, las proyecta y las recomputa.
POR_NOMBRE: Mapping[str, FuenteDeCorrida] = {f.nombre: f for f in (BDNS, BOE)}

#: Los nombres de las fuentes, en ese orden.
FUENTES: tuple[str, ...] = tuple(POR_NOMBRE)
