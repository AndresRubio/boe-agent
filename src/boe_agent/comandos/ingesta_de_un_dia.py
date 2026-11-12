"""Punto de entrada de la unidad 2: ingerir un día de BDNS en L0.

    python -m boe_agent.comandos.ingesta_de_un_dia 2026-09-03

Abre la conexión configurada en `BOE_AGENT_DSN`, aplica las migraciones
pendientes e ingiere ese día en L0. Un día, no un rango: el barrido de
varios es la unidad 3 (`comandos/barrido.py`), que llama aquí día a día.

`ingerir_dia` vive aquí y no en `db/paginas_redactadas`: es el bucle que une
la fuente con el almacén --pagina, filtra en el borde y llama a
`guardar_pagina` página a página--, y un almacén que toma un `Cliente` y
pagina es un almacén que sale a la red.
"""

from collections.abc import Callable
from datetime import date
import sys

import psycopg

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
    """Trae `dia` entero de `concesiones/busqueda` y lo deja en L0.

    Recorre todas las páginas, aplica el filtro de alcance en el borde y
    guarda los supervivientes de cada página en su propia transacción.

    Devuelve el resumen del recorrido (`paginas`, `desde_pagina`,
    `recibidos`, `registros`, `descartados`, `total_elements`) más el
    reparto por estado (`nuevas`, `sin_cambios`, `modificadas`,
    `recontadas`, `redeclaradas`), uno por cada estado que
    `guardar_pagina` puede devolver.

    **Reanuda un día interrumpido en vez de volver a la página 0**: antes de
    pedir nada le pregunta a L0 por dónde se quedó y le pasa la respuesta a
    `recorrer_dia`. Sobre un día de 220 páginas, un fallo en la 200 pasa de
    costar 220 peticiones a 21. `desde_pagina` dice por dónde acabó empezando:
    0 si no había nada que reanudar o si la reanudación no encajaba.

    Ojo al leer `registros` y `descartados`: son los de **este** recorrido, no
    la cobertura almacenada del día -- ésa la da `cobertura()`.

    Lanza -- sin deshacer las páginas ya confirmadas, que son observaciones
    válidas -- `VentanaVacia` si la fuente declara cero registros para el
    día (un vacío sospechoso es un error, no un dato, también al grano de
    ventana), `PaginacionIncompleta` si no se puede afirmar que el día se
    recorrió entero, `FiltroDeFechaIgnorado` si llegan registros de otro
    día, `PersonaFisicaEnL0` si algo sin filtrar llega al borde de
    escritura, `PaginaIncoherente` si la fuente trae más registros de los
    que se le pidieron, y lo que lance el cliente HTTP (`BloqueoWAF`,
    `RespuestaInvalida`) ante una respuesta que no es dato.

    `al_completar(pagina, estado)`, si se pasa, se llama según cada página se
    confirma.

    Transacción: la de `guardar_pagina`, una por página; esta función hace
    `rollback` de la lectura de reanudación antes de empezar a pedir. Sale a la
    red a través de `cliente`.

    Por qué: lo escrito antes de un fallo es estado real, así que un informe
    emitido sólo al final se lo lleva la excepción. La `ventana` se almacena en
    ISO y no en el `dd/mm/yyyy` de la API porque `09/03/2026` -- el mismo día
    con día y mes intercambiados -- devuelve otro día sin error.
    """
    ventana = dia.isoformat()
    # Los contadores salen de `paginas_redactadas.CONTADOR` y no de un dict
    # escrito al lado: con dos listas, un estado nuevo sumaría sobre una clave
    # que nadie lee y el resumen informaría de menos páginas de las que se
    # tocaron.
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

    # El único sitio donde el almacén le cuenta a la fuente qué hay almacenado,
    # y lo hace con cinco valores desnudos: `fuentes/` no ve una conexión ni
    # una consulta. El `rollback` cierra la transacción de sólo lectura, que
    # si no sostendría un snapshot durante toda la descarga.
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


def _main() -> None:
    """Punto de entrada: aplica las migraciones pendientes e ingiere un día
    en L0, contra la base configurada en BOE_AGENT_DSN. Antes de aplicar toma
    el cerrojo de corrida; si otra corrida lo tiene, el comando sale con 3
    (`registro.correr`).

    Un script, no un CLI: sin argparse, sin opciones. El día se pasa en ISO
    como único argumento.
    """
    if len(sys.argv) != 2:
        raise SystemExit(
            "uso: python -m boe_agent.comandos.ingesta_de_un_dia AAAA-MM-DD"
        )
    dia = date.fromisoformat(sys.argv[1])

    conn = abrir()
    try:
        with Cliente() as cliente:
            # Se informa de cada página según se confirma, no al final: si
            # la descarga se rompe a mitad, lo ya escrito sigue siendo
            # visible sin consultar la base.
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

    registro.correr("ingesta_de_un_dia", _main, argumentos=sys.argv[1:])
