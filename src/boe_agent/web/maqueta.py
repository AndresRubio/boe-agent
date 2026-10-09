"""Cómo se reparten en tarjetas los bloques de una página de informe (diseño
de la interfaz, 2026-10-07, §3).

Capa `web/`, pura como `forma.py`: ni E/S, ni Jinja. `forma` dice qué forma
tiene cada línea; aquí se decide sólo dónde va cada bloque: en qué tarjeta,
y qué medidas seguidas se dibujan juntas (sus barras alineadas en columna).

Invariante, que comprueban `tests/web/test_maqueta.py` y la prueba de las
páginas: **cada bloque sale exactamente una vez y en su orden**. Recorrer las
tarjetas, sus tramos y los hijos de cada tramo devuelve la lista de bloques
de entrada, tal cual (`bloques_de`). Nada se reordena: un bloque que no
encaja en la tarjeta abierta abre otra, nunca salta a una anterior.

Por qué aparte de `app.py`: la regla §4.1 de la demo se vigila sobre el
HTML; si una agrupación perdiera un bloque, la prueba de las páginas lo
vería, pero sólo con los datos de la semilla. Pura, se prueba con líneas al
azar sin base.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from boe_agent.web.forma import Bloque, libro_de


@dataclass(frozen=True)
class Tramo:
    """Un trozo del cuerpo de una tarjeta.

    - `medidas`: medidas seguidas del mismo libro, en una rejilla común;
      `rotulo` es el libro que el dibujo nombra encima (su prefijo `libro/`
      se oculta en cada línea), o `None` si ya lo nombra la tarjeta o el
      grupo de arriba.
    - `panel`: un `grupo` (su línea en `bloques`) con las medidas que le
      siguen en `hijos`.
    - cualquier otro: el tipo de su único bloque."""

    tipo: str
    bloques: tuple[Bloque, ...] = ()
    rotulo: str | None = None
    hijos: tuple["Tramo", ...] = ()


@dataclass(frozen=True)
class Tarjeta:
    """Una tarjeta: su cabecera (un bloque `seccion` o `grupo`, o `None`), su
    libro si es la tarjeta de un libro (cobertura, inicio), y su cuerpo."""

    cabecera: Bloque | None
    tramos: tuple[Tramo, ...] = field(default=())
    libro: str | None = None


def _libro_del_grupo(bloque: Bloque) -> str | None:
    """El libro que nombra un `grupo [libro]:`, o `None`."""
    for parte in bloque.lineas[0].partes:
        if parte.papel == "libro":
            return parte.texto
    return None


def _medidas_seguidas(bloques: Sequence[Bloque], i: int, contexto: str | None
                      ) -> tuple[list[Tramo], int]:
    """Las medidas que empiezan en `i`, en un tramo por cada libro seguido, y
    el índice del primer bloque que ya no es medida."""
    tramos: list[Tramo] = []
    while i < len(bloques) and bloques[i].tipo == "medida":
        libro = libro_de(bloques[i])
        j = i
        while j < len(bloques) and bloques[j].tipo == "medida" and libro_de(bloques[j]) == libro:
            j += 1
        rotulo = libro if libro is not None and libro != contexto else None
        tramos.append(Tramo("medidas", tuple(bloques[i:j]), rotulo=rotulo))
        i = j
    return tramos, i


def tramos(bloques: Sequence[Bloque], libro: str | None = None) -> tuple[Tramo, ...]:
    """El cuerpo de una tarjeta. `libro` es el de la tarjeta, si lo tiene:
    sus medidas no llevan rótulo."""
    salida: list[Tramo] = []
    i = 0
    while i < len(bloques):
        bloque = bloques[i]
        if bloque.tipo == "grupo":
            hijos, i = _medidas_seguidas(bloques, i + 1, _libro_del_grupo(bloque) or libro)
            salida.append(Tramo("panel", (bloque,), hijos=tuple(hijos)))
        elif bloque.tipo == "medida":
            hijos, i = _medidas_seguidas(bloques, i, libro)
            salida.extend(hijos)
        else:
            salida.append(Tramo(bloque.tipo, (bloque,)))
            i += 1
    return tuple(salida)


def por_cabecera(bloques: Iterable[Bloque], abre: frozenset[str]) -> list[Tarjeta]:
    """Una tarjeta nueva en cada bloque cuyo tipo está en `abre` (las
    secciones `##` de métricas y de la ficha, los grupos de `buscar`); lo de
    antes de la primera, en una tarjeta sin cabecera."""
    tarjetas: list[tuple[Bloque | None, list[Bloque]]] = []
    for bloque in bloques:
        if bloque.tipo in abre:
            tarjetas.append((bloque, []))
        elif tarjetas:
            tarjetas[-1][1].append(bloque)
        else:
            tarjetas.append((None, [bloque]))
    return [Tarjeta(cabecera, tramos(cuerpo)) for cabecera, cuerpo in tarjetas]


def por_libro(bloques: Iterable[Bloque]) -> list[Tarjeta]:
    """Una tarjeta por cada tramo seguido de líneas de un mismo libro
    (`concesiones/…`, `contratos/…`): las de cobertura y las del inicio. Un
    bloque sin libro se queda en la tarjeta abierta (o abre una sin libro)."""
    tarjetas: list[tuple[str | None, list[Bloque]]] = []
    for bloque in bloques:
        libro = libro_de(bloque)
        if not tarjetas or (libro is not None and libro != tarjetas[-1][0]):
            tarjetas.append((libro, [bloque]))
        else:
            tarjetas[-1][1].append(bloque)
    return [Tarjeta(None, tramos(cuerpo, libro), libro=libro) for libro, cuerpo in tarjetas]


def bloques_de(tarjetas: Iterable[Tarjeta]) -> list[Bloque]:
    """Los bloques de `tarjetas` en el orden en que se dibujan: la invariante
    es que sea la lista de entrada."""
    salida: list[Bloque] = []

    def recorrer(lista: Iterable[Tramo]) -> None:
        for tramo in lista:
            salida.extend(tramo.bloques)
            recorrer(tramo.hijos)

    for tarjeta in tarjetas:
        if tarjeta.cabecera is not None:
            salida.append(tarjeta.cabecera)
        recorrer(tarjeta.tramos)
    return salida
