"""Punto de entrada de sólo lectura que imprime las vistas `v_metrica_*`,
cada una seguida de sus compañeras.

Capa `comandos/`: abre la conexión y la cierra. **No aplica ninguna
migración** -- el sexto modo de sólo lectura del proyecto, junto a
`barrido --completitud`, `comandos/conciliacion.py`,
`comandos/cobertura.py`, `comandos/retrasos.py` y `comandos/buscar.py`.
Aplicar migraciones congela sus checksums, comentarios incluidos, para
siempre; ese gesto se reserva al propietario, no a quien sólo quiere leer
una métrica.

Uso: `python -m boe_agent.comandos.metricas [AAAA-MM [AAAA-MM]]`: sin meses,
todo lo cargado; con uno, ese mes; con dos, de uno a otro, los dos incluidos
(A8, DA8-1). Un mes mal escrito, un periodo al revés o más de dos argumentos
salen con 2 y el uso, antes de medir ni de conectar.

Invariantes:
- Antes de la primera métrica, siempre, el bloque `## periodo: …` (DA8-4,
  B8): qué meses se pidieron (o `todo lo cargado`), cómo se fecha cada libro,
  y de los datos -- las filas de `v_cobertura` de `FIGURAS_DE_PERIODO` --
  qué meses de BDNS se barrieron y qué días del BOE tienen sumario. Un mes
  pedido sin datos en un libro (sin ventana barrida; sin ningún día con
  sumario) sale diciéndolo en ese libro, nunca se omite; los meses seguidos
  sin datos, en una sola línea con su cuenta (`cobertura.lineas_periodo`).
- Con un periodo, las catorce vistas, `v_cobertura` y `v_cobertura_paginas`
  lo leen de `SET LOCAL boe.periodo_desde` y `boe.periodo_hasta` (`0033`,
  `0036`, `0039`), puestos en la MISMA transacción que todas las lecturas
  (`lectura.leer_varias`). Una base sin `0036` sale con 2 nombrándola: sus
  compañeras serían de todo lo cargado.
- Cada vista sale como un bloque `## <vista> [<libro>] (N filas)`, con la
  cuenta VERDADERA, una línea con los nombres de columna (salvo
  `v_metrica_ruta`, que lleva su propia cabecera) y como mucho
  `MAXIMO_FILAS` filas (el resto, `… y M filas más`), e **inmediatamente
  después** `compañeras [<libro>]:` con TODAS las filas de `v_cobertura` de ese libro
  (`ventana IS NULL`) en la forma de `comandos/cobertura.py`. Con un periodo,
  ese bloque se parte en dos por la marca de la población (A8b, DA8b-6):
  `compañeras [<libro>] (del periodo):` y `compañeras [<libro>] (de todo lo
  cargado, no tienen fecha):`. Una métrica sin sus compañeras no se imprime:
  las dos salen del mismo bucle.
- Las compañeras de `v_cobertura_paginas` (`0039`) salen sólo en el bloque de
  su vista, tras las de `v_cobertura` y en su misma cabecera
  (`COMPANERAS_PROPIAS`): `lote sin CPV legible` tras `v_metrica_cpv`,
  `adjudicatario sin marca PYME` tras `v_metrica_pyme`. Las doce vistas de
  antes imprimen lo mismo que sin ellas.
- Ninguna cuota sale como porcentaje suelto: `top1 = euros_top1/euros = %`,
  con `db.entidades.Cuota` como única definición del cociente. `hhi` se
  imprime tal cual, porque no tiene forma de par.
- Las tres vistas de contratos de `0035` (A5: el top-3 del órgano, la
  dependencia del adjudicatario y los pares órgano→adjudicatario) van justo
  detrás de `v_metrica_concentracion_organo`. El chat no las ve (diseño
  `2026-10-17-unidad-a5-metricas-contratos-design.md` DA5-1); el informe y la
  página `/metricas`, sí. Una base sin `0035` sale con 2 nombrándolas.
- Las dos de `0039` (A2b+A3b: el CPV del anuncio y la marca PYME de cada
  adjudicación) van justo detrás de `v_metrica_procedimiento`. El chat tampoco
  las ve (diseño `2026-10-19-unidad-a2b-a3b-paginas-design.md` DAb-1). Una base
  sin `0039` sale con 2 nombrándolas, con `v_cobertura_paginas`.
- `AVISOS` pone su aviso entre la cabecera de su vista y sus filas:
  `AVISO_PRIORIDADES` en `v_metrica_composicion`, `AVISO_CPV` (las filas del CPV
  no se suman entre sí) y `AVISO_PYME` (sin la marca no es "no PYME").
  `NO_COMPUTABLES` cierra el informe: lo que falta se nombra, nunca se
  imprime como cero. Tras él, el comando imprime `ETIQUETA_COMPROMISOS`
  (A9): las cifras son compromisos, no pagos. No es de `lineas_informe`: la
  página `/metricas` la lleva de `base.html`, y con las dos saldría dos veces.
- `v_metrica_ruta` (P5b) sale como horquilla: por nivel1, las cuatro rutas
  lado a lado en pares `n/N` y `e/E`, R5 y R6 debajo de la directa, **ningún
  porcentaje**, y debajo el error medido de `regex-v1` en cada conjunto de
  prueba, enero y febrero, uno debajo del otro y nunca sumados
  (`cargar_prueba` y `cargar_prueba_febrero`, P5c): los dos conjuntos salen
  de poblaciones y cuotas distintas. Cada bloque nombra su mes y a quién
  etiquetó (de sus propias filas) y decide su propia línea del suelo. Los dos
  se calculan al ejecutarse ANTES de conectar: si cualquiera de los dos
  ficheros falla, sale con 2 sin imprimir nada, nombrándolo. Con una `VERSION` que no es la del
  conjunto de prueba (`VERSION_DE_LA_PRUEBA`), una sola línea que lo dice y
  ni error ni horquilla.
- Sale con 0, **salvo con el esquema a medias (sale con 2)**, nombrando lo
  que falta.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p7-metricas-design.md` §2.1.
"""

import sys
from collections.abc import Sequence
from typing import NamedTuple

# `comandos/cobertura.py`: los ayudantes puros de un comando hermano
# (AGENTS.md): `lineas_periodo`, que también escribe el periodo de la ficha,
# la marca de las compañeras que siguieron el periodo y su comprobación.
from boe_agent.comandos.cobertura import MARCA_DEL_PERIODO, exigir_el_periodo, lineas_periodo
from boe_agent.db.conexion import conectar
from boe_agent.db.entidades import Cuota
from boe_agent.db.ficha import CONSULTA_PERIODO, FIGURAS_DE_PERIODO
from boe_agent.db.lectura import leer_varias
from boe_agent.db.migraciones import EsquemaIncompleto
from boe_agent.dominio.clasificador_ruta import ORDEN_CLASES, VERSION, Evaluacion, evaluar
from boe_agent.dominio.compromisos import ETIQUETA_COMPROMISOS

# `dominio/periodo.py` (A8b): estaban aquí, y `web/app.py` los sigue nombrando
# `metricas.Periodo`, `metricas.PeriodoNoValido` y `metricas.leer_periodo`.
from boe_agent.dominio.periodo import LINEA_DE_FECHAS, Periodo, PeriodoNoValido, leer_periodo
from boe_agent.dominio.ruta_concesion import (
    ConjuntoSinEtiquetar,
    cargar_prueba,
    cargar_prueba_febrero,
)

#: La versión que midió el conjunto de prueba empaquetado. Con otra
#: `VERSION` en el código, el error medido no se imprime, y la horquilla
#: tampoco.
#:
#: Por qué: `regex-v1` se midió una sola vez sobre ese conjunto (DP5-5), y
#: ninguna versión nueva puede reclamar su cifra de enero; su prueba es la
#: de otros meses (DP5-9, PROGRESS §35).
VERSION_DE_LA_PRUEBA = "regex-v1"

#: Las vistas, en el orden del informe.
VISTAS = (
    "v_metrica_concentracion_convocante",
    "v_metrica_dependencia_beneficiario",
    "v_metrica_pares_repetidos",
    "v_metrica_composicion",
    "v_metrica_fin_de_mes",
    "v_metrica_concentracion_organo",
    # A5 (`0035`): las tres de contratos que el libro de concesiones ya tenía.
    "v_metrica_concentracion_organo_top3",
    "v_metrica_dependencia_adjudicatario",
    "v_metrica_pares_organo_adjudicatario",
    "v_metrica_solapamiento",
    "v_metrica_procedimiento",  # S6b (`0026`): la mezcla de procedimientos.
    # A2b+A3b (`0039`): el CPV del anuncio y la marca PYME, sólo en las páginas.
    "v_metrica_cpv",
    "v_metrica_pyme",
    "v_metrica_ruta",  # P5b (`0027`): la horquilla de la ruta de concesión.
)

#: Las vistas, `v_cobertura`, `v_cobertura_paginas` y las tablas base que leen
#: -- el grano es la tabla, por el mismo motivo que `comandos/cobertura.py` da.
#: Las dos vistas auxiliares de `0039` (`v_cpv_anuncio`, `v_adjudicacion_pyme`)
#: no están: las métricas las leen con los derechos de su dueño, y esta lista es
#: la de los permisos del rol de las páginas (DAb-3).
TABLAS_EXIGIDAS = VISTAS + (
    "v_cobertura",
    "v_cobertura_paginas",
    "concesion",
    "convocante",
    "convocante_grafia",
    "entidad",
    "contrato",
    "organo",
    "v_ruta_convocatoria",
    "ruta_convocatoria",
)

#: El libro (o libros) de cada vista según el diseño §2, para la cabecera de
#: una vista sin filas: una vista vacía sigue teniendo compañeras.
LIBROS = {
    "v_metrica_concentracion_convocante": ("concesiones",),
    "v_metrica_dependencia_beneficiario": ("concesiones",),
    "v_metrica_pares_repetidos": ("concesiones",),
    "v_metrica_composicion": ("concesiones", "contratos"),
    "v_metrica_fin_de_mes": ("concesiones",),
    "v_metrica_concentracion_organo": ("contratos",),
    "v_metrica_concentracion_organo_top3": ("contratos",),
    "v_metrica_dependencia_adjudicatario": ("contratos",),
    "v_metrica_pares_organo_adjudicatario": ("contratos",),
    "v_metrica_solapamiento": ("contratos",),
    "v_metrica_procedimiento": ("contratos",),
    "v_metrica_cpv": ("contratos",),
    "v_metrica_pyme": ("contratos",),
    "v_metrica_ruta": ("concesiones",),
}

#: Las columnas tras `libro` y el orden de las filas, por vista.
#:
#: El orden es por dinero, de mayor a menor, con la clave como desempate
#: (B13): `MAXIMO_FILAS` corta ahí, y por clave las filas impresas eran las
#: de los ids más bajos, no las cifras más grandes; la clave hace que dos
#: corridas coincidan. La composición va por libro y eje, y dentro de cada
#: eje por dinero; el solapamiento, por los euros de contratos y después por
#: los de concesiones, nunca sumados, ni para ordenar. `fin_de_mes` es una
#: serie y va por mes; la ruta, en su orden fijo de nivel1. `NULLS LAST`: un
#: dinero nulo no encabeza la lista (`DESC` los pondría primero).
#:
#: `euros_compartidos` (S9c, `0029`) es el dinero de los lotes con varios
#: adjudicatarios, cada lote una vez: en el órgano, la parte de `euros` que
#: ningún adjudicatario reparte (`euros_top1` y `hhi` son sólo del dinero
#: propio); en el solapamiento, el de los lotes que el NIF comparte, que
#: `euros_contratos` no incluye. En la dependencia y en los pares (A5, `0035`)
#: es lo mismo que en el solapamiento, por adjudicatario o por par: cada lote
#: compartido una vez POR ADJUDICATARIO, así que nunca se suma a `euros` ni
#: entre filas (un lote de 39 adjudicatarios contaría 39 veces).
#:
#: En `v_metrica_cpv` (A2b, `0039`) un anuncio con varios códigos cuenta en cada
#: uno, así que `anuncios`, `lotes` y `euros` no se suman entre filas (DA2b-3):
#: los totales, una vez por lote, son los de `v_metrica_procedimiento`. En
#: `v_metrica_pyme` (A3b) cada lote tiene un comprador, y todo se suma entre
#: filas (DA3b-2).
COLUMNAS = {
    "v_metrica_concentracion_convocante": (
        ("convocante_id", "concesiones", "beneficiarios", "euros",
         "euros_top1", "euros_top3", "hhi"), "euros DESC NULLS LAST, convocante_id"),
    "v_metrica_dependencia_beneficiario": (
        ("clave", "concesiones", "convocantes", "euros",
         "euros_convocante_principal", "convocante_principal"), "euros DESC NULLS LAST, clave"),
    "v_metrica_pares_repetidos": (
        ("convocante_id", "clave", "concesiones", "meses_distintos", "euros"),
        "euros DESC NULLS LAST, convocante_id, clave"),
    "v_metrica_composicion": (
        ("eje", "valor", "filas", "euros"), "libro, eje, euros DESC NULLS LAST, valor"),
    "v_metrica_fin_de_mes": (
        ("mes", "concesiones", "euros", "euros_ultimo_dia", "euros_ultimos_3_dias"), "mes"),
    "v_metrica_concentracion_organo": (
        ("nif_organo", "contratos", "adjudicatarios", "euros", "euros_sin_clave",
         "euros_top1", "hhi", "euros_compartidos"), "euros DESC NULLS LAST, nif_organo"),
    "v_metrica_concentracion_organo_top3": (
        ("nif_organo", "adjudicatarios", "euros", "euros_top3"),
        "euros DESC NULLS LAST, nif_organo"),
    "v_metrica_dependencia_adjudicatario": (
        ("nif", "contratos", "organos", "euros", "euros_organo_principal", "organo_principal",
         "euros_compartidos"), "euros DESC NULLS LAST, nif"),
    "v_metrica_pares_organo_adjudicatario": (
        ("nif_organo", "nif", "contratos", "anuncios", "meses_distintos", "euros",
         "euros_compartidos"), "euros DESC NULLS LAST, nif_organo, nif"),
    "v_metrica_solapamiento": (
        ("nif", "contratos", "euros_contratos", "concesiones", "euros_concesiones",
         "euros_compartidos"),
        "euros_contratos DESC NULLS LAST, euros_concesiones DESC NULLS LAST, nif"),
    "v_metrica_procedimiento": (
        ("procedimiento_codigo", "procedimientos_raw", "anuncios", "lotes", "euros",
         "euros_sin_clave"), "euros DESC NULLS LAST, procedimiento_codigo"),
    "v_metrica_cpv": (
        ("cpv_codigo", "cpv_etiquetas", "anuncios", "lotes", "euros"),
        "euros DESC NULLS LAST, cpv_codigo"),
    "v_metrica_pyme": (
        ("nif_organo", "contratos", "contratos_pyme", "lotes", "lotes_pyme", "euros",
         "euros_lotes_pyme", "euros_lotes_mixtos"), "euros DESC NULLS LAST, nif_organo"),
    "v_metrica_ruta": (
        ("version", "nivel1", "convocatorias", "euros",
         "convocatorias_concesion_directa", "euros_concesion_directa",
         "convocatorias_r5", "euros_r5", "convocatorias_r6", "euros_r6",
         "convocatorias_concurrencia_competitiva", "euros_concurrencia_competitiva",
         "convocatorias_convenio", "euros_convenio",
         "convocatorias_sin_determinar", "euros_sin_determinar"),
        "array_position(ARRAY['ESTADO', 'AUTONOMICA', 'LOCAL', 'OTROS'], nivel1), nivel1"),
}

#: Las columnas que son numerador de una cuota: `columna -> (etiqueta,
#: denominador)`. Se imprimen como `etiqueta = n/d = %`, nunca sueltas.
#:
#: `v_metrica_cpv` no tiene par (DAb-3): la cuota de un código sobre todos los
#: lotes invitaría a sumar las filas hasta un 100 %, y los códigos se solapan.
PARES = {
    "v_metrica_concentracion_convocante": {
        "euros_top1": ("top1", "euros"), "euros_top3": ("top3", "euros")},
    "v_metrica_dependencia_beneficiario": {
        "euros_convocante_principal": ("principal", "euros")},
    "v_metrica_concentracion_organo": {"euros_top1": ("top1", "euros")},
    "v_metrica_concentracion_organo_top3": {"euros_top3": ("top3", "euros")},
    "v_metrica_dependencia_adjudicatario": {
        "euros_organo_principal": ("principal", "euros")},
    # A3b (DAb-3): un lote es PYME si lo son todos sus adjudicatarios, y mixto
    # si unos sí y otros no; el resto de `euros` es de lotes sin ninguno marcado.
    "v_metrica_pyme": {
        "contratos_pyme": ("pyme", "contratos"),
        "lotes_pyme": ("lotes_pyme", "lotes"),
        "euros_lotes_pyme": ("euros_pyme", "euros"),
        "euros_lotes_mixtos": ("mixtos", "euros")},
}

AVISO_PRIORIDADES = (
    "AVISO: contar registros no es contar euros, y una subvención no es gasto.\n"
    "Sanidad y defensa se financian por presupuesto y por contratos, no por\n"
    "subvenciones: un gráfico de prioridades hecho sólo con subvenciones se\n"
    "equivoca en una dirección conocida, y tiene que decirlo donde se muestre."
)

AVISO_CPV = (
    "AVISO: un anuncio con varios códigos CPV cuenta en cada uno de ellos, así que anuncios,\n"
    "lotes y euros no se suman entre filas. Dentro de una fila cada lote cuenta una vez; los\n"
    "totales, una vez por lote, están en v_metrica_procedimiento."
)

AVISO_PYME = (
    "AVISO: pyme cuenta las adjudicaciones cuyo adjudicatario lleva la frase «El adjudicatario es\n"
    "una PYME.» en el anuncio. El BOE no publica un «no»: sin la marca, el anuncio no lo dice de\n"
    "ese adjudicatario, lo que no quiere decir que no sea PYME. lotes_pyme y euros_pyme son los\n"
    "lotes con todos sus adjudicatarios marcados, y mixtos los que tienen unos marcados y otros no."
)

#: El aviso de cada vista que lo lleva, entre su cabecera y sus filas. Un
#: elemento de varias líneas, como lo imprime un solo `print`.
AVISOS = {
    "v_metrica_composicion": AVISO_PRIORIDADES,
    "v_metrica_cpv": AVISO_CPV,
    "v_metrica_pyme": AVISO_PYME,
}

#: Las figuras de `v_cobertura_paginas` (`0039`) que cada vista imprime tras las
#: de `v_cobertura` (DAb-2). Una figura sale sólo tras su vista: las doce de
#: antes no cambian. Un test exige que cada figura de la vista esté aquí, para
#: que una nueva no quede sin imprimir.
COMPANERAS_PROPIAS = {
    "v_metrica_cpv": ("lote sin CPV legible",),
    "v_metrica_pyme": ("adjudicatario sin marca PYME",),
}

#: S6b (2026-09-25) quitó "mezcla de procedimientos": es `v_metrica_procedimiento`.
#: P5b (2026-09-25) quitó "ruta de concesión": es `v_metrica_ruta`, con su error.
NO_COMPUTABLES = (
    "no computable: finalidad — `concesion` no tiene esa columna (S8 §4.2);"
    " llegará cuando se ingieran convocatorias",
    "no computable: lotes desiertos — `contrato` sólo guarda lotes adjudicados;"
    " los desiertos y las bajas de la decisión 16 no se almacenan (S8 §4.2)",
)

#: Filas impresas por vista, como en `comandos/buscar.py`; la cuenta
#: verdadera va en la cabecera y el resto se nombra en una última línea.
MAXIMO_FILAS = 20

CONSULTA_COMPANERAS = (
    "SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura"
    " WHERE ventana IS NULL ORDER BY libro, figura"
)

#: Las compañeras de las páginas (`0039`), en la forma de `CONSULTA_COMPANERAS`.
CONSULTA_COMPANERAS_PAGINAS = (
    "SELECT libro, figura, numerador, denominador, poblacion FROM v_cobertura_paginas"
    " WHERE ventana IS NULL ORDER BY libro, figura"
)

USO = (
    "uso: python -m boe_agent.comandos.metricas [AAAA-MM [AAAA-MM]]"
    "   (sin meses: todo lo cargado; uno: ese mes; dos: de uno a otro, los dos incluidos)"
)

#: `v_periodo` (`0033`), la vista que lee los dos ajustes, no se exige aparte:
#: las tres vistas de `0035`, que están en `TABLAS_EXIGIDAS`, la leen, así que
#: una base que las tiene la tiene. Tampoco está en `TABLAS_EXIGIDAS`: el rol
#: de las páginas no la lee (la lee la métrica, con los derechos de su dueño),
#: y esa lista es la de sus permisos. Que `v_cobertura` siga el periodo
#: (`0036`) se sabe por sus filas (`cobertura.exigir_el_periodo`).

#: Las dos cabeceras de las compañeras con un periodo (A8b, DA8b-6): las filas
#: cuya población lleva `MARCA_DEL_PERIODO`, y las que no tienen fecha.
NOTA_DEL_PERIODO = "(del periodo)"
NOTA_SIN_FECHA = "(de todo lo cargado, no tienen fecha)"


class Lectura(NamedTuple):
    """Lo que el informe lee, todo de una misma instantánea: las filas de
    cada vista, las compañeras sin ventana, las filas del periodo de los
    datos (`CONSULTA_PERIODO`: de todo lo cargado, y con un periodo sólo las
    ventanas de dentro, `0036`) y las compañeras de las páginas
    (`CONSULTA_COMPANERAS_PAGINAS`, `0039`)."""

    filas: dict[str, list[tuple]]
    companeras: list[tuple]
    del_periodo: list[tuple]
    companeras_paginas: list[tuple]


def _consulta(vista: str) -> str:
    columnas, orden = COLUMNAS[vista]
    return f"SELECT libro, {', '.join(columnas)} FROM {vista} ORDER BY {orden}"


def _cuota(numerador, denominador) -> str:
    """`n/d = %`, o `-/d = sin clave` cuando no hay numerador que ofrecer.

    Por qué: `Cuota.porcentaje` hace `float(numerador)` sin comprobar `None`
    -- una cuota nunca fabrica sola un numerador, así que no lo esperaba.
    Aquí sí puede llegar `None`: `v_metrica_concentracion_organo.euros_top1`
    es `max(euros) FILTER (WHERE NOT sin_clave)`, y cuando el único
    adjudicatario de un órgano llega con el NIF enmascarado ningún euro pasa
    el filtro (medido en la base de desarrollo, 2026-09-25: S2830149G, un
    contrato, `euros_sin_clave = euros = 76047.78`). Ese `None` no es "0 €",
    es "no hay ningún adjudicatario con clave de quien tomar un top1" -- el
    mismo hueco que `Cuota.porcentaje` ya distingue de un 0 % cuando falta el
    denominador, aquí del lado del numerador. El camino es general a
    cualquier entrada de `PARES`, no sólo a esta vista: cualquier numerador
    que llegue `None` (de un `MAX`/`SUM` sobre un `FILTER` sin filas) sale
    igual, sin tocar `Cuota`."""
    if numerador is None:
        return f"-/{denominador} = sin clave"
    cuota = Cuota(numerador, denominador, "")
    porcentaje = "sin denominador" if cuota.porcentaje is None else f"{cuota.porcentaje:.3f}%"
    return f"{numerador}/{denominador} = {porcentaje}"


def _valor(v) -> str:
    return "-" if v is None else str(v)


def _fila(vista: str, fila: tuple) -> str:
    columnas, _ = COLUMNAS[vista]
    valores = dict(zip(columnas, fila[1:]))
    pares = PARES.get(vista, {})
    partes = []
    for columna in columnas:
        if columna in pares:
            etiqueta, denominador = pares[columna]
            partes.append(f"{etiqueta} = {_cuota(valores[columna], valores[denominador])}")
        else:
            partes.append(_valor(valores[columna]))
    return "   " + " · ".join(partes)


def _cabecera_columnas(vista: str) -> str:
    columnas, _ = COLUMNAS[vista]
    pares = PARES.get(vista, {})
    nombres = [
        f"{pares[c][0]} = {c}/{pares[c][1]}" if c in pares else c for c in columnas
    ]
    return "   " + " · ".join(nombres)


def _linea_companera(fila: tuple) -> str:
    _, figura, numerador, denominador, poblacion = fila
    return f"   {figura}: {_cuota(numerador, denominador)}  [{poblacion}]"


def lineas_companeras(
    libro: str, companeras: list[tuple], *, con_periodo: bool = False
) -> list[str]:
    """El bloque `compañeras [<libro>]:` con las filas de ese libro, en la
    forma de `comandos/cobertura.py`, en su orden. Con `con_periodo`
    (`v_cobertura` leída con un periodo, `0036`), nunca esa cabecera sino dos
    bloques: `compañeras [<libro>] (del periodo):`, siempre, con las filas
    cuya población lleva `MARCA_DEL_PERIODO`, y, si queda alguna,
    `compañeras [<libro>] (de todo lo cargado, no tienen fecha):` con las
    demás. La población sale tal como la da la vista, marca incluida.

    Por qué cada fila va a su bloque por su marca (DA8b-2, DA8b-6): una fila
    nueva no puede quedar en el bloque equivocado por una lista que la
    olvidó. Por qué la cabecera la decide `con_periodo` y no las filas: con
    un periodo, una fila sin marca es de todo lo cargado, y bajo la cabecera
    de siempre se leería como del periodo (revisión de A8b). La tarjeta del
    chat, que lee sin periodo, no lo pasa y sale como siempre.

    Por qué es público: la página de chat de la demo imprime con él la
    cobertura de un libro, con el mismo texto que el informe."""
    del_libro = [fila for fila in companeras if fila[0] == libro]
    if not con_periodo:
        return [f"compañeras [{libro}]:", *map(_linea_companera, del_libro)]
    del_periodo = [fila for fila in del_libro if fila[4].endswith(MARCA_DEL_PERIODO)]
    sin_fecha = [fila for fila in del_libro if not fila[4].endswith(MARCA_DEL_PERIODO)]
    lineas = [f"compañeras [{libro}] {NOTA_DEL_PERIODO}:", *map(_linea_companera, del_periodo)]
    if sin_fecha:
        lineas += [f"compañeras [{libro}] {NOTA_SIN_FECHA}:", *map(_linea_companera, sin_fecha)]
    return lineas


#: El nombre de cada clase en la horquilla. `concesion_directa` incluye R6
#: (un destinatario nombrado), que el título deja inferir pero no dice: por
#: eso la columna es "directa (título)" y nunca "dicha en el título", y R5 y
#: R6 salen como subfilas con sus pares (DP5b-9; decisión del controlador,
#: delegada por el dueño, 2026-09-25).
_ETIQUETAS_RUTA = {
    "concesion_directa": "directa (título)",
    "concurrencia_competitiva": "concurrencia_competitiva",
    "convenio": "convenio",
    "sin_determinar": "sin_determinar",
}

#: Las dos subfilas de `directa (título)`, en este orden: (sufijo de columna
#: de `v_metrica_ruta`, nombre en el informe). Las dos están DENTRO de la
#: directa; no se suman a ella.
_SUBFILAS_DIRECTA = (
    ("r5", "de ellas R5, asignaciones fijadas por destinatario"),
    ("r6", "de ellas R6, un destinatario nombrado (inferido, no dicho)"),
)


def _par(numerador, denominador) -> str:
    """`n/d`, sin porcentaje: la horquilla no lleva ninguno."""
    return f"{numerador}/{denominador}"


def _etiquetadores(etiquetas) -> tuple[str, ...]:
    """Los valores distintos de `etiquetador` de las filas etiquetadas de
    `etiquetas`, ordenados.

    Por qué: quién etiquetó el conjunto de prueba sale del fichero, no de
    una constante; si un día lo revisa o lo etiqueta una persona, el informe
    lo dice sin tocar este módulo."""
    return tuple(sorted({e.etiquetador for e in etiquetas if e.etiquetador is not None}))


def _quien_etiqueto(etiquetadores: tuple[str, ...]) -> str:
    """`etiquetadas por <valores>`, y `, un modelo, sin revisar por una
    persona` si todos los valores empiezan por `claude-`, `, en parte un
    modelo, sin revisar por una persona` si sólo alguno, y nada más si
    ninguno.

    Por qué: el dueño declinó la revisión humana de las etiquetas el
    2026-09-25 (PROGRESS §35); todo lo que se apoya en ellas lo dice, y una
    persona entre los etiquetadores no quita que el resto sea de un modelo."""
    texto = f"etiquetadas por {', '.join(etiquetadores)}"
    de_modelo = [e.startswith("claude-") for e in etiquetadores]
    if de_modelo and all(de_modelo):
        texto += ", un modelo, sin revisar por una persona"
    elif any(de_modelo):
        texto += ", en parte un modelo, sin revisar por una persona"
    return texto


def _enumerar(nombres: list[str]) -> str:
    """`A`, `A y B`, `A, B y C`."""
    if len(nombres) < 2:
        return "".join(nombres)
    return f"{', '.join(nombres[:-1])} y {nombres[-1]}"


class Medida(NamedTuple):
    """El error medido de `VERSION` en un conjunto de prueba: el mes que
    cubre, su evaluación por estrato y quién etiquetó sus filas.

    Por qué: el fichero de prueba no trae la fecha de las concesiones (sólo
    la de la etiqueta), así que el mes viaja con la medida en vez de
    escribirse dentro de `_lineas_error`; con dos meses, un mes escrito a
    mano en la cabecera sería falso para uno de los dos."""

    mes: str
    evaluaciones: tuple[Evaluacion, ...]
    etiquetadores: tuple[str, ...]


def _lineas_error(medida: Medida) -> list[str]:
    """El error medido de `VERSION` en el conjunto de prueba de `medida.mes`, por estrato:
    las cuatro clases, con el nombre de la horquilla, con precisión y
    exhaustividad en pares y con n; un estrato sin filas de prueba lo dice.
    La cabecera nombra a quien etiquetó (`_quien_etiqueto`). La última línea
    dice si la cifra de directas es un suelo -- sólo si su precisión es `n/n`
    con `n > 0` en TODOS --, con su exhaustividad y la de ESTADO; si algún
    estrato no tiene filas de prueba, nombra los estratos en que se midió.

    Por qué se calcula aquí y no se copia: el dueño pidió el error al lado
    de la horquilla cada vez, sacado del fichero empaquetado al ejecutarse;
    una cifra copiada seguiría ahí el día que dejara de ser verdad. Cada
    mes es un bloque con su propia línea del suelo: nunca se suman dos meses
    (DP5c-6)."""
    evaluaciones, etiquetadores = medida.evaluaciones, medida.etiquetadores
    por_estrato = {e.estrato: e for e in evaluaciones}
    todos = por_estrato["TODOS"]
    lineas = [
        f"   error medido de {VERSION} en el conjunto de prueba ({todos.filas} convocatorias"
        f" de {medida.mes} {_quien_etiqueto(etiquetadores)}; no es la población de arriba):"
    ]
    for e in evaluaciones:
        if not e.filas:
            lineas.append(f"      {e.estrato}: 0 convocatorias en prueba, sin error medido")
            continue
        partes = [
            f"{_ETIQUETAS_RUTA[clase]} precisión"
            f" {_par(e.precision[clase].numerador, e.precision[clase].denominador)}"
            f" · exhaustividad {_par(e.exhaustividad[clase].numerador, e.exhaustividad[clase].denominador)}"
            for clase in ORDEN_CLASES
        ]
        lineas.append(f"      {e.estrato} ({e.filas}): " + "; ".join(partes))
    estratos = [e for e in evaluaciones if e.estrato != "TODOS"]
    ambito = ""
    if any(not e.filas for e in estratos):
        ambito = " para " + _enumerar([e.estrato for e in estratos if e.filas])
    directa = _ETIQUETAS_RUTA["concesion_directa"]
    p = todos.precision["concesion_directa"]
    r = todos.exhaustividad["concesion_directa"]
    estado = por_estrato["ESTADO"].exhaustividad["concesion_directa"]
    if p.denominador and p.numerador == p.denominador:
        lineas.append(
            f"   {directa} es un suelo{ambito}: precisión {_par(p.numerador, p.denominador)}"
            f" (en prueba, todo lo que marcó como directa lo era) y exhaustividad"
            f" {_par(r.numerador, r.denominador)} (en prueba se le escaparon las demás);"
            f" en ESTADO, exhaustividad {_par(estado.numerador, estado.denominador)}"
        )
    else:
        lineas.append(
            f"   {directa} NO es un suelo{ambito}: precisión {_par(p.numerador, p.denominador)}"
            f" y exhaustividad {_par(r.numerador, r.denominador)}; en ESTADO, exhaustividad"
            f" {_par(estado.numerador, estado.denominador)}"
        )
    return lineas


def _lineas_ruta(filas: list[tuple], medidas: tuple[Medida, ...]) -> list[str]:
    """La horquilla de `v_metrica_ruta` y, debajo, su error medido en cada
    mes de `medidas`, en ese orden y sin sumarlos. Si la
    vista sirve otra versión que `VERSION`, una sola línea que lo dice: el
    error medido sería de otro clasificador, y la horquilla no sale sin él.
    Lo mismo si `VERSION` no es `VERSION_DE_LA_PRUEBA`: el error del
    conjunto de prueba es de `regex-v1` y no se hereda (DP5-5, DP5-9).
    Todas las líneas empiezan por tres espacios, como las filas de las demás
    vistas. No toca la base.

    Por qué la cabecera nombra la población: `v_metrica_ruta` sólo cuenta
    convocatorias con ruta clasificada, así que N y E no son todas las de
    su nivel1 (un nivel1 sin ninguna clasificada ni aparece); las que faltan
    las cuentan las compañeras `convocatoria sin ruta clasificada` y
    `dinero de convocatoria sin ruta`."""
    columnas, _ = COLUMNAS["v_metrica_ruta"]
    versiones = sorted({fila[1] for fila in filas})
    if versiones != [VERSION]:
        return [
            f"   la vista sirve {', '.join(versiones)} y el clasificador del código es {VERSION}:"
            " su error medido no es el de la vista, y la horquilla no se imprime sin él"
        ]
    if VERSION != VERSION_DE_LA_PRUEBA:
        return [
            f"   el clasificador del código es {VERSION} y el conjunto de prueba empaquetado"
            f" mide {VERSION_DE_LA_PRUEBA}: una versión nueva no hereda ese error (su prueba"
            " es la de otros meses), y la horquilla no se imprime sin él"
        ]
    lineas = [
        f"   ruta de concesión según el título ({VERSION}), por nivel1, sobre las convocatorias"
        " con ruta clasificada (las que no la tienen, en las compañeras): convocatorias n/N"
        " · euros e/E, lado a lado; nunca una cuota única"
    ]
    for fila in filas:
        v = dict(zip(columnas, fila[1:]))
        n, e = v["convocatorias"], v["euros"]
        lineas.append(f"   {v['nivel1']}: {n} convocatorias · {e} €")
        for clase in ORDEN_CLASES:
            lineas.append(
                f"      {_ETIQUETAS_RUTA[clase]}: {_par(v[f'convocatorias_{clase}'], n)}"
                f" convocatorias · {_par(v[f'euros_{clase}'], e)} €"
            )
            if clase == "concesion_directa":
                for regla, nombre in _SUBFILAS_DIRECTA:
                    lineas.append(
                        f"         {nombre}: {_par(v[f'convocatorias_{regla}'], n)}"
                        f" convocatorias · {_par(v[f'euros_{regla}'], e)} €"
                    )
    for medida in medidas:
        lineas.extend(_lineas_error(medida))
    return lineas


def lineas_del_periodo(del_periodo: Sequence[tuple], periodo: Periodo | None) -> list[str]:
    """El bloque `## periodo: …` (DA8-4): lo pedido, `LINEA_DE_FECHAS` y lo
    que dicen los datos (`cobertura.lineas_periodo`), de todo lo cargado sin
    periodo y sólo de sus meses con él. Pura.

    Por qué siempre, también sin periodo (B8): un informe dice de qué meses
    es a partir de los datos, no de una frase escrita a mano."""
    if periodo is None:
        return ["## periodo: todo lo cargado, sin filtro de meses", LINEA_DE_FECHAS,
                *lineas_periodo(del_periodo)]
    return [f"## periodo: {periodo.rotulo()}", LINEA_DE_FECHAS,
            *lineas_periodo(del_periodo, periodo.meses())]


def lineas_informe(
    filas: dict[str, list[tuple]],
    companeras: list[tuple],
    medidas: tuple[Medida, ...],
    *,
    del_periodo: Sequence[tuple],
    companeras_paginas: Sequence[tuple],
    periodo: Periodo | None = None,
) -> list[str]:
    """Las líneas del informe: primero el bloque del periodo
    (`lineas_del_periodo`); después, por vista y en el orden de `VISTAS`, su
    cabecera, su aviso (`AVISOS`), sus filas y en seguida el bloque de
    compañeras de cada libro que sirve, con las de `companeras_paginas` que
    `COMPANERAS_PROPIAS` da a la vista detrás de las de `companeras`; al final,
    las líneas de `NO_COMPUTABLES`. No toca la base y no sale a la red. La ruta
    sale con su error medido de cada mes debajo, del mismo paso del bucle. Cada
    aviso es un solo elemento (de varias líneas), como lo imprime un solo
    `print`.

    `del_periodo` no tiene valor por defecto: sin él el bloque diría
    `ninguno` de unos datos que nadie leyó. `companeras_paginas` tampoco: sin
    ellas, los bloques del CPV y de las PYME saldrían sin su compañera propia.

    Por qué: la métrica y sus compañeras salen del mismo paso del bucle
    para que no exista un camino que dé una sin las otras; y lo que el
    comando imprime y lo que pinta la web son estas mismas líneas."""
    lineas: list[str] = lineas_del_periodo(del_periodo, periodo)
    for vista in VISTAS:
        filas_vista = filas[vista]
        libros = tuple(dict.fromkeys(f[0] for f in filas_vista)) or LIBROS[vista]
        lineas.append(f"## {vista} [{', '.join(libros)}] ({len(filas_vista)} filas)")
        if vista in AVISOS:
            lineas.append(AVISOS[vista])
        if not filas_vista:
            lineas.append("(sin filas)")
        elif vista == "v_metrica_ruta":
            lineas.extend(_lineas_ruta(filas_vista, medidas))
        else:
            lineas.append(_cabecera_columnas(vista))
            for fila in filas_vista[:MAXIMO_FILAS]:
                lineas.append(_fila(vista, fila))
            if len(filas_vista) > MAXIMO_FILAS:
                lineas.append(f"   … y {len(filas_vista) - MAXIMO_FILAS} filas más")
        propias = COMPANERAS_PROPIAS.get(vista, ())
        de_la_vista = [*companeras, *(f for f in companeras_paginas if f[1] in propias)]
        for libro in libros:
            lineas.extend(lineas_companeras(libro, de_la_vista, con_periodo=periodo is not None))
    lineas.extend(NO_COMPUTABLES)
    return lineas


def _informar(
    filas: dict[str, list[tuple]],
    companeras: list[tuple],
    medidas: tuple[Medida, ...],
    *,
    del_periodo: Sequence[tuple],
    companeras_paginas: Sequence[tuple],
    periodo: Periodo | None = None,
) -> None:
    """Imprime `lineas_informe`, una por línea, y después
    `ETIQUETA_COMPROMISOS` (A9). No devuelve nada.

    Por qué la etiqueta aquí y no en `lineas_informe`: la web pinta esas
    líneas dentro de `base.html`, que ya la lleva en toda página."""
    for linea in lineas_informe(filas, companeras, medidas, del_periodo=del_periodo,
                                companeras_paginas=companeras_paginas, periodo=periodo):
        print(linea)
    print(ETIQUETA_COMPROMISOS)


class MedidaImposible(Exception):
    """Un conjunto de prueba que no se pudo cargar o medir.

    Por qué una excepción y no `SystemExit`: la página `/metricas` de la demo
    tiene que poder decirlo en una página; el comando lo sigue imprimiendo
    por stderr y saliendo con 2 (`_medir`)."""

    def __init__(self, fichero: str, causa: Exception):
        super().__init__(f"no se puede medir el error de {VERSION} en {fichero}: {causa}")
        self.fichero = fichero
        self.causa = causa


def medir(mes: str, fichero: str, cargar) -> Medida:
    """Carga un conjunto de prueba y mide `VERSION` en él. Lanza
    `MedidaImposible` nombrando el fichero si no se puede."""
    try:
        prueba = cargar()
        return Medida(mes, evaluar(prueba), _etiquetadores(prueba))
    except (ValueError, FileNotFoundError, ConjuntoSinEtiquetar) as exc:
        raise MedidaImposible(fichero, exc) from exc


def medidas() -> tuple[Medida, Medida]:
    """Las dos medidas que el informe imprime, enero y febrero, en ese orden."""
    return (
        medir("enero de 2025", "ruta_concesion_prueba.csv", cargar_prueba),
        medir("febrero de 2025", "ruta_concesion_prueba_febrero.csv", cargar_prueba_febrero),
    )


def _medir(mes: str, fichero: str, cargar) -> Medida:
    """`medir`, y si no se puede, el mensaje por stderr y salida con 2.

    Por qué: con dos ficheros, un mensaje sin nombre no diría cuál falló."""
    try:
        return medir(mes, fichero, cargar)
    except MedidaImposible as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from exc


#: Los nombres de las tres lecturas que no son una vista de `VISTAS`.
_COMPANERAS = "compañeras"
_DEL_PERIODO = "periodo"
_COMPANERAS_PAGINAS = "compañeras de las páginas"


def leer_metricas(conn, periodo: Periodo | None = None) -> Lectura:
    """Las filas de cada vista de `VISTAS`, las compañeras sin ventana (de
    `v_cobertura` y de `v_cobertura_paginas`) y las filas del periodo de los
    datos, todas en UNA transacción de sólo lectura
    (`leer_varias`), que antes de la primera consulta comprueba
    `TABLAS_EXIGIDAS`; con `periodo`, sus dos ajustes (`Periodo.ajustes`) se
    ponen con `SET LOCAL` antes de todo. Lanza `EsquemaIncompleto` (sin
    envolverla), también con un periodo sobre una base sin `0036`, en la que
    ninguna compañera lleva la marca (`cobertura.exigir_el_periodo`). No
    cierra `conn`; la transacción se deshace.

    Por qué una sola: los ajustes de `SET LOCAL` mueren con su transacción,
    y una vista leída en otra saldría de todo lo cargado bajo la cabecera de
    un mes; y una instantánea para todo hace que las métricas, sus
    compañeras y el periodo describan los mismos datos (pendientes D5).
    Por qué basta con las tablas: las tres vistas de `0035` leen `v_periodo`
    (`0033`) y las columnas de `0029`, así que una base que las tiene tiene
    también esas dos migraciones; una que no, sale nombrándolas con la suya
    (`migraciones.MIGRACION_DE_RELACION`). Hasta A5 se comprobaban aparte la
    función de `0029` y, con periodo, `v_periodo`: ya no podían faltar solas."""
    consultas: dict = {vista: (_consulta(vista), None) for vista in VISTAS}
    consultas[_COMPANERAS] = (CONSULTA_COMPANERAS, None)
    consultas[_DEL_PERIODO] = (CONSULTA_PERIODO, {"figuras": list(FIGURAS_DE_PERIODO)})
    consultas[_COMPANERAS_PAGINAS] = (CONSULTA_COMPANERAS_PAGINAS, None)
    leidas = leer_varias(
        conn, tablas=TABLAS_EXIGIDAS, consultas=consultas,
        ajustes=None if periodo is None else periodo.ajustes(),
    )
    if periodo is not None:
        exigir_el_periodo(fila[4] for fila in leidas[_COMPANERAS])
    return Lectura(
        filas={vista: leidas[vista] for vista in VISTAS},
        companeras=leidas[_COMPANERAS],
        del_periodo=leidas[_DEL_PERIODO],
        companeras_paginas=leidas[_COMPANERAS_PAGINAS],
    )


def _main(argv: list[str] | None = None) -> None:
    """Lee el periodo de `argv` (por defecto `sys.argv[1:]`; si no es uno,
    el motivo y `USO` por stderr y sale con 2, antes de medir ni conectar),
    las vistas `v_metrica_*`, las filas de `v_cobertura` sin ventana y las
    del periodo de la base configurada en `BOE_AGENT_DSN`, e imprime el
    informe. **No aplica ninguna migración y no escribe nada**: lo que
    necesita del esquema lo comprueba `db.lectura`; si falta algo lo nombra
    por stderr y sale con 2. Cierra siempre la conexión. No sale a la red.

    Transacción: las de `leer_metricas`, deshechas -- este comando no
    confirma nada porque no cambia nada.

    Por qué: aplicar migraciones congela sus checksums para siempre, y ese
    gesto se reserva al propietario; una base sin `0019` no tiene métricas
    que leer, una sin `0035` no tiene las tres de contratos de A5, y una sin
    `0039` no tiene las del CPV y las PYME ni sus compañeras: decirlo,
    nombrando lo que falta, es la única salida honesta. El error de `regex-v1`
    se mide antes de conectar, en los dos meses: sin él no hay horquilla, y
    sin horquilla no se abre la base."""
    try:
        periodo = leer_periodo(sys.argv[1:] if argv is None else argv)
    except PeriodoNoValido as exc:
        print(f"{exc}\n{USO}", file=sys.stderr)
        raise SystemExit(2) from exc
    medidas = (
        _medir("enero de 2025", "ruta_concesion_prueba.csv", cargar_prueba),
        _medir("febrero de 2025", "ruta_concesion_prueba_febrero.csv", cargar_prueba_febrero),
    )
    conn = conectar()
    try:
        leida = leer_metricas(conn, periodo)
    except EsquemaIncompleto as exc:
        print(f"no se pueden leer las métricas: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    finally:
        conn.close()

    _informar(leida.filas, leida.companeras, medidas, del_periodo=leida.del_periodo,
              companeras_paginas=leida.companeras_paginas, periodo=periodo)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("metricas", _main, argumentos=sys.argv[1:])
