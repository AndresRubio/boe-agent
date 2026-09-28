"""Las etiquetas a mano de la ruta de concesión: el cargador de P4.

Capa `dominio/`: sólo librería estándar (`csv`, `datetime`, `functools`,
`importlib.resources`) y `boe_agent.dominio.errores` (dominio -> dominio).
No abre conexiones, no sale a la red y no importa `db/`.

Invariantes:
- `CLASES` y `NIVELES` se escriben una sola vez; P5 los importa.
- Una fila etiquetada lleva siempre `etiquetador` y `fecha_etiqueta` ISO;
  una fila sin etiqueta no lleva ninguno de los dos.
- `balance` sirve pares (`Par`), nunca una tasa suelta.
- `conjunto_evaluable` nunca devuelve una fila sin etiqueta, y lanza
  `ConjuntoSinEtiquetar` antes de que nadie publique una precisión sobre
  menos de `MINIMO_POR_ESTRATO` etiquetas en un estrato.

Decisiones:
- **DP4-4** Un estrato con menos de `MINIMO_POR_ESTRATO` *filas* en total
  (OTROS tiene 20 en el fichero publicado) está exento del mínimo: no
  bloquea `conjunto_evaluable`, y la exención se imprime -- en la población
  de su par en `balance` (` (exento: n < 30 filas)`) y en el mensaje de
  `ConjuntoSinEtiquetar` cuando otros estratos fallan. Por qué: exigir 30
  etiquetas a un estrato de 20 filas haría el conjunto inevaluable para
  siempre; ocultar la exención haría pasar 20 por 30.

Spec: `docs/superpowers/specs/2026-09-23-unidad-p4-etiquetas-design.md` (P4-C3..C5).
"""

from __future__ import annotations

import csv
import functools
import io
import re
from datetime import date
from importlib import resources
from pathlib import Path
from typing import NamedTuple

from boe_agent.dominio.errores import ErrorIngesta

CLASES = frozenset(
    {"concurrencia_competitiva", "concesion_directa", "convenio", "sin_determinar"}
)
NIVELES = frozenset({"ESTADO", "AUTONOMICA", "LOCAL", "OTROS"})
#: El orden en que se imprimen los estratos.
_ORDEN_NIVELES = ("ESTADO", "AUTONOMICA", "LOCAL", "OTROS")
#: DP4-2.
MINIMO_POR_ESTRATO = 30

_PAQUETE_DATOS = "boe_agent.datos"
_NOMBRE_CSV = "ruta_concesion_etiquetas.csv"
_NOMBRE_PRUEBA = "ruta_concesion_prueba.csv"
_NOMBRE_PRUEBA_FEBRERO = "ruta_concesion_prueba_febrero.csv"
_FECHA_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


class ConjuntoSinEtiquetar(ErrorIngesta):
    """Un estrato no exento tiene menos de `MINIMO_POR_ESTRATO` etiquetas.

    Por qué: es la guarda que P5 debe tocar antes de imprimir una precisión;
    una cifra sobre cinco etiquetas no es una medida."""


class Etiqueta(NamedTuple):
    """Una fila del CSV de etiquetas; los tres campos opcionales son `None`
    mientras la fila no está etiquetada."""

    id_convocatoria: int
    nivel1: str
    convocatoria: str
    ruta_concesion: str | None
    etiquetador: str | None
    fecha_etiqueta: date | None
    nota: str


class Par(NamedTuple):
    """Una cifra con su denominador y el nombre de su población pegados.

    Copia local de `db.entidades.Cuota` (`dominio/` no importa `db/`)."""

    numerador: int
    denominador: int
    poblacion: str

    @property
    def porcentaje(self) -> float | None:
        """`None` cuando el denominador es cero, **no** `0.0`.

        Por qué: una cuota sobre una población vacía no es "0 %"."""
        if not self.denominador:
            return None
        return self.numerador * 100 / self.denominador


def _leer(ruta: Path | None, nombre: str) -> str:
    if ruta is not None:
        return ruta.read_text(encoding="utf-8")
    return resources.files(_PAQUETE_DATOS).joinpath(nombre).read_text(encoding="utf-8")


def _opcional(fila: dict, campo: str) -> str | None:
    valor = (fila.get(campo) or "").strip()
    return valor or None


def _cargar(nombre: str, ruta: Path | None) -> tuple[Etiqueta, ...]:
    etiquetas: list[Etiqueta] = []
    vistos: set[int] = set()
    for fila in csv.DictReader(io.StringIO(_leer(ruta, nombre), newline="")):
        crudo = (fila.get("id_convocatoria") or "").strip()
        try:
            id_conv = int(crudo)
        except ValueError as exc:
            raise ValueError(f"id_convocatoria no entero en {nombre}: {crudo!r}") from exc
        if id_conv in vistos:
            raise ValueError(f"id_convocatoria repetido en {nombre}: {id_conv}")
        vistos.add(id_conv)
        nivel1 = (fila.get("nivel1") or "").strip()
        if nivel1 not in NIVELES:
            raise ValueError(f"nivel1 {nivel1!r} fuera de NIVELES en {nombre} ({id_conv})")
        convocatoria = (fila.get("convocatoria") or "").strip()
        if not convocatoria:
            raise ValueError(f"convocatoria vacía en {nombre} ({id_conv})")
        clase = _opcional(fila, "ruta_concesion")
        etiquetador = _opcional(fila, "etiquetador")
        fecha_txt = _opcional(fila, "fecha_etiqueta")
        if clase is not None:
            if clase not in CLASES:
                raise ValueError(f"ruta_concesion {clase!r} fuera de CLASES en {nombre} ({id_conv})")
            if etiquetador is None:
                raise ValueError(f"etiqueta sin etiquetador en {nombre} ({id_conv})")
            if fecha_txt is None:
                raise ValueError(f"etiqueta sin fecha_etiqueta en {nombre} ({id_conv})")
        elif etiquetador is not None or fecha_txt is not None:
            raise ValueError(
                f"etiquetador/fecha_etiqueta sin etiqueta en {nombre} ({id_conv})"
            )
        fecha = None
        if fecha_txt is not None:
            if not _FECHA_ISO.fullmatch(fecha_txt):
                raise ValueError(f"fecha_etiqueta no ISO {fecha_txt!r} en {nombre} ({id_conv})")
            try:
                fecha = date.fromisoformat(fecha_txt)
            except ValueError as exc:
                raise ValueError(
                    f"fecha_etiqueta no válida {fecha_txt!r} en {nombre} ({id_conv})"
                ) from exc
        etiquetas.append(
            Etiqueta(id_conv, nivel1, convocatoria, clase, etiquetador, fecha,
                     (fila.get("nota") or "").strip())
        )
    return tuple(etiquetas)


@functools.cache
def cargar_etiquetas(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]:
    """Las filas del CSV de etiquetas, en orden de fichero.

    Lanza `ValueError` si un `id_convocatoria` se repite o no es entero, si
    un `nivel1` no está en `NIVELES`, si `convocatoria` está vacía, si una
    `ruta_concesion` no vacía no está en `CLASES`, si una etiqueta no trae
    `etiquetador` o `fecha_etiqueta`, si alguno de esos dos viene sin
    etiqueta, o si la fecha no es ISO `YYYY-MM-DD`. No sale a la red.

    Devuelve una tupla, no una lista: está cacheada con `functools.cache`
    por `ruta` (como `tipo_entidad`), y un resultado mutable compartido por
    la caché se podría editar desde fuera.

    Por qué: una etiqueta sin autor ni fecha es una etiqueta que nadie puede
    auditar; el error temprano es lo que hace el fichero fiable como dato."""
    return _cargar(_NOMBRE_CSV, ruta)


@functools.cache
def cargar_prueba(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]:
    """Las filas del conjunto de prueba de P5 (`ruta_concesion_prueba.csv`),
    con la misma validación que `cargar_etiquetas`.

    Por qué: P5 mide la regex una sola vez sobre convocatorias que nadie vio al
    escribirla (DP5-1, DP5-5); el fichero es otro, la regla de validez es la misma."""
    return _cargar(_NOMBRE_PRUEBA, ruta)


@functools.cache
def cargar_prueba_febrero(*, ruta: Path | None = None) -> tuple[Etiqueta, ...]:
    """Las filas del conjunto de prueba de febrero de 2025 de P5c
    (`ruta_concesion_prueba_febrero.csv`), con la misma validación que
    `cargar_etiquetas` y `cargar_prueba`.

    Por qué: la población de febrero son las convocatorias con una concesión
    vigente fechada en febrero, sin las de los dos ficheros de enero (DP5c-1);
    la primera medida de `regex-v1` (enero) se hizo con la regex a la vista de
    quien la escribía, y otro mes es la única forma de ver si aguanta. El
    fichero es otro, la regla de validez es la misma."""
    return _cargar(_NOMBRE_PRUEBA_FEBRERO, ruta)


def _exento(filas: int) -> bool:
    return filas < MINIMO_POR_ESTRATO


def balance(etiquetas) -> dict[str, Par]:
    """Por estrato, en orden ESTADO, AUTONOMICA, LOCAL, OTROS: el par
    `etiquetadas / filas`, con población `convocatorias muestreadas de <nivel1>`
    y ` (exento: n < 30 filas)` si el estrato está exento (DP4-4). Un estrato
    sin filas sale como `0/0`.

    Por qué: pares, nunca una tasa -- la regla del reportero de P7."""
    salida: dict[str, Par] = {}
    for nivel in _ORDEN_NIVELES:
        del_nivel = [e for e in etiquetas if e.nivel1 == nivel]
        hechas = sum(1 for e in del_nivel if e.ruta_concesion is not None)
        poblacion = f"convocatorias muestreadas de {nivel}"
        if _exento(len(del_nivel)):
            poblacion += f" (exento: n < {MINIMO_POR_ESTRATO} filas)"
        salida[nivel] = Par(hechas, len(del_nivel), poblacion)
    return salida


def conjunto_evaluable(etiquetas) -> tuple[Etiqueta, ...]:
    """Sólo las filas etiquetadas, si todo estrato no exento tiene al menos
    `MINIMO_POR_ESTRATO` etiquetas.

    Lanza `ConjuntoSinEtiquetar` nombrando cada estrato corto con su par, y
    los exentos como exentos (DP4-4).

    Por qué: P5 no puede publicar una precisión sobre un conjunto que no
    alcanza el mínimo, y el error dice exactamente cuánto falta."""
    pares = balance(etiquetas)
    cortos = [
        f"{nivel} {p.numerador}/{p.denominador}"
        for nivel, p in pares.items()
        if not _exento(p.denominador) and p.numerador < MINIMO_POR_ESTRATO
    ]
    if cortos:
        exentos = [
            f"{nivel} {p.numerador}/{p.denominador} (exento: n < {MINIMO_POR_ESTRATO} filas)"
            for nivel, p in pares.items()
            if _exento(p.denominador)
        ]
        mensaje = (
            f"estratos por debajo de {MINIMO_POR_ESTRATO} etiquetas: " + ", ".join(cortos)
        )
        if exentos:
            mensaje += "; " + ", ".join(exentos)
        raise ConjuntoSinEtiquetar(mensaje)
    return tuple(e for e in etiquetas if e.ruta_concesion is not None)
