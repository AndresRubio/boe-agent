"""Punto de entrada de sólo lectura que mide la regex de la ruta de concesión.

No abre conexión, no aplica migraciones y no sale a la red. Lee los tres
ficheros empaquetados de etiquetas e imprime tres bloques: primero el de prueba
de enero (la primera medida de `regex-v1`), después el de prueba de febrero (la
segunda) y al final el de desarrollo (visto al escribir la regex; optimista).
Los meses no se suman (diseño 2026-09-28-unidad-p5c-prueba-febrero §4).

Invariantes:
- Toda cifra sale como par `n/d = x.x%`; un denominador cero sale `0/0 = sin
  filas`. Nunca un porcentaje suelto.
- Sale con 0 al imprimir, con 2 si un fichero no pasa la validación o un estrato
  no exento no llega a 30 etiquetas.

Spec: `docs/superpowers/specs/2026-09-24-unidad-p5-clasificador-design.md`.
"""

from __future__ import annotations

import sys

from boe_agent.dominio.clasificador_ruta import (
    ORDEN_CLASES, METODO, VERSION, evaluar,
)
from boe_agent.dominio.ruta_concesion import (
    ConjuntoSinEtiquetar, Par, cargar_etiquetas, cargar_prueba, cargar_prueba_febrero,
)

USO = (
    "uso: python -m boe_agent.comandos.evaluar_ruta\n"
    "  (sin argumentos; puntúa la regex de la ruta con sus tres "
    "ficheros de etiquetas; ni base ni red)"
)


def formatear_par(p: Par) -> str:
    """`n/d = x.x%`, o `0/0 = sin filas`: el par siempre delante."""
    if not p.denominador:
        return f"{p.numerador}/{p.denominador} = sin filas"
    return f"{p.numerador}/{p.denominador} = {p.porcentaje:.1f}%"


def informar(titulo: str, evaluaciones) -> None:
    """Imprime un bloque: su título y, por estrato, la matriz, precisión y
    exhaustividad por clase, y la cuota directa etiquetada frente a la predicha.
    Un estrato sin filas imprime sólo `<estrato>: 0 convocatorias (sin filas)`."""
    total = next(e.filas for e in evaluaciones if e.estrato == "TODOS")
    print(f"{titulo}: {total} convocatorias")
    for e in evaluaciones:
        if not e.filas:
            print(f"  {e.estrato}: 0 convocatorias (sin filas)")
            continue
        print(f"  {e.estrato}: {e.filas} convocatorias")
        print("    matriz (fila = etiquetada, columna = predicha): " + " · ".join(ORDEN_CLASES))
        for a in ORDEN_CLASES:
            print(f"      {a}: " + " · ".join(str(e.matriz[(a, b)]) for b in ORDEN_CLASES))
        for clase in ORDEN_CLASES:
            print(
                f"    {clase}: precisión {formatear_par(e.precision[clase])}"
                f" · exhaustividad {formatear_par(e.exhaustividad[clase])}"
            )
        print(
            f"    directa etiquetada {formatear_par(e.directa_etiquetada)}"
            f" · predicha {formatear_par(e.directa_predicha)}"
        )


def _medir(nombre: str, cargar):
    """Evalúa `cargar()` o sale con 2 si el fichero falta, no vale o le falta
    el mínimo. La carga y la evaluación van en `try` separados: un `ValueError`
    de `evaluar`/`clasificar` no debe reportarse como un fichero inservible."""
    try:
        etiquetas = cargar()
    except (ValueError, FileNotFoundError) as exc:
        print(f"no se puede evaluar el conjunto de {nombre}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    try:
        return evaluar(etiquetas)
    except ConjuntoSinEtiquetar as exc:
        print(f"no se puede evaluar el conjunto de {nombre}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def _main() -> None:
    """Imprime la medida de prueba de enero, la de febrero y después la de
    desarrollo.

    Febrero usa un sorteo nuevo etiquetado a ciegas, y cada mes sale con su
    propio bloque. La de desarrollo sale al final y dice que es optimista. Los
    tres ficheros se cargan y evalúan antes de imprimir nada: uno inservible no
    deja una salida a medias."""
    enero = _medir("prueba de enero", cargar_prueba)
    febrero = _medir("prueba de febrero", cargar_prueba_febrero)
    desarrollo = _medir("desarrollo", cargar_etiquetas)
    print(f"clasificador: {METODO} {VERSION}")
    informar("prueba de enero (primera medida de regex-v1)", enero)
    informar("prueba de febrero (segunda medida de regex-v1)", febrero)
    informar("desarrollo (vista al escribir la regex; optimista)", desarrollo)


if __name__ == "__main__":
    from boe_agent.comandos import registro

    registro.correr("evaluar_ruta", _main, uso=USO)
