"""Punto de entrada que ingiere un día de BDNS en L0:

    python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03

Abre la conexión de `BOE_AGENT_DSN`, aplica las migraciones pendientes e
ingiere ese día en L0. Un día, no un rango: el barrido de varios es
`comandos/barrido.py`.

`ingerir_dia` vive aquí y no en `db/paginas_redactadas` porque es el bucle que
une la fuente con el almacén (pagina, filtra en el borde y llama a
`guardar_pagina` página a página), y un almacén que toma un `Cliente` y
pagina sale a la red.
"""

from collections.abc import Callable
from datetime import date
import sys

import psycopg

from boe_agent.comandos.argumentos import leer_dia
from boe_agent.db import paginas_redactadas
from boe_agent.db.escritura import abrir
from boe_agent.fuentes import bdns
from boe_agent.red.cliente import Cliente


def ingerir_dia(
    conn: psycopg.Connection,
    cliente: Cliente,
    dia: date,
    *,
    page_size: int = paginas_redactadas.PAGE_SIZE_POR_DEFECTO,
    al_completar: Callable[[int, str], None] | None = None,
) -> dict:
    """Trae `dia` entero de `concesiones/busqueda` y lo deja en L0: recorre
    todas las páginas, aplica el filtro de alcance en el borde y guarda los
    supervivientes de cada página en su propia transacción.

    Devuelve el resumen del recorrido (`paginas`, `desde_pagina`, `recibidos`,
    `registros`, `descartados`, `total_elements`) más el reparto por estado
    (`nuevas`, `sin_cambios`, `modificadas`, `recontadas`, `redeclaradas`).
    `registros` y `descartados` son los de este recorrido, no la cobertura
    almacenada del día, que da `cobertura()`.

    Reanuda un día interrumpido en vez de volver a la página 0: antes de pedir
    nada pregunta a L0 por dónde se quedó y se lo pasa a `recorrer_dia`. En un
    día de 220 páginas, un fallo en la 200 pasa de costar 220 peticiones a 21.
    `desde_pagina` dice por dónde acabó empezando: 0 si no había nada que
    reanudar o la reanudación no encajaba.

    Lanza, sin deshacer las páginas ya confirmadas (son observaciones válidas):
    `VentanaVacia` si la fuente declara cero registros para el día (un vacío
    sospechoso es un error, no un dato, también al grano de ventana),
    `PaginacionIncompleta` si no se puede afirmar que el día se recorrió
    entero, `FiltroDeFechaIgnorado` si llegan registros de otro día,
    `PersonaFisicaEnL0` si algo sin filtrar llega al borde de escritura,
    `PaginaIncoherente` si la fuente trae más registros de los que se le
    pidieron, y lo que lance el cliente HTTP (`BloqueoWAF`, `RespuestaInvalida`)
    ante una respuesta que no es dato.

    `al_completar(pagina, estado)`, si se pasa, se llama según cada página se
    confirma: lo escrito antes de un fallo es estado real, y un informe emitido
    sólo al final se lo llevaría la excepción.

    Transacción: la de `guardar_pagina`, una por página; hace `rollback` de la
    lectura de reanudación antes de pedir. Sale a la red a través de `cliente`.

    La `ventana` se almacena en ISO y no en el `dd/mm/yyyy` de la API porque
    `09/03/2026`, el mismo día con día y mes intercambiados, devuelve otro día
    sin error.
    """
    ventana = dia.isoformat()
    # Salen de `paginas_redactadas.CONTADOR`: con una lista aparte, un estado
    # nuevo sumaría sobre una clave que nadie lee y el resumen informaría de
    # menos páginas de las tocadas.
    contadores = dict.fromkeys(paginas_redactadas.CONTADOR.values(), 0)

    def al_recibir(pagina: bdns.PaginaConcesiones) -> None:
        estado = paginas_redactadas.guardar_pagina(
            conn,
            fuente=paginas_redactadas.FUENTE_BDNS,
            endpoint=bdns.ENDPOINT_CONCESIONES,
            ventana=ventana,
            page_size=pagina.page_size,
            pagina=pagina.numero,
            total_elements=pagina.total_elements,
            registros=pagina.registros,
            descartados=pagina.descartados,
            source_url=pagina.url,
        )
        contadores[paginas_redactadas.CONTADOR[estado]] += 1
        if al_completar is not None:
            al_completar(pagina.numero, estado)

    # Es el único sitio donde el almacén le cuenta a la fuente qué hay
    # almacenado, con cinco valores desnudos: `fuentes/` no ve una conexión ni
    # una consulta. El `rollback` cierra la transacción de sólo lectura, que si
    # no sostendría un snapshot durante toda la descarga.
    reanudacion = paginas_redactadas.reanudacion_almacenada(
        conn,
        ventana=ventana,
        fuente=paginas_redactadas.FUENTE_BDNS,
        endpoint=bdns.ENDPOINT_CONCESIONES,
        page_size=page_size,
    )
    conn.rollback()

    resumen = bdns.recorrer_dia(
        cliente,
        dia=dia,
        page_size=page_size,
        al_recibir=al_recibir,
        reanudacion=reanudacion,
    )
    return {**resumen, **contadores}


USO = "uso: python -m boe_agent.comandos.ingesta_de_un_dia AAAA-MM-DD"


def _main() -> None:
    """Aplica las migraciones pendientes e ingiere un día en L0, contra la base
    de `BOE_AGENT_DSN`. Antes de aplicar toma el cerrojo de corrida; si otra
    corrida lo tiene, el comando sale con 3 (`registro.correr`).
    """
    if len(sys.argv) != 2:
        raise SystemExit(USO)
    dia = leer_dia(sys.argv[1], USO)

    conn = abrir()
    try:
        with Cliente() as cliente:
            # Se informa de cada página según se confirma: si la descarga se
            # rompe a mitad, lo ya escrito se ve sin consultar la base.
            resumen = ingerir_dia(
                conn,
                cliente,
                dia,
                al_completar=lambda pagina, estado: print(
                    f"página {pagina}: {estado}"
                ),
            )
            print(resumen)
    finally:
        conn.close()


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("ingesta_de_un_dia", _main, uso=USO, argumentos=sys.argv[1:])
