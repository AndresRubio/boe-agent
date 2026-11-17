"""La puerta de coste (diseño 2026-10-09-unidad-g1-guardrails-chat §2.1): el
coste estimado del plan contra un máximo, antes de abrir el cursor.

Recibe el `EXPLAIN (FORMAT JSON)` ya decodificado (`ejecucion.plan`) y no toca
la base.

Sólo cuenta el coste total de la raíz: es la única cifra del plan que resume
todo el trabajo estimado, y es lo que separa un producto cartesiano
(`concesion a, concesion b`: 124.961.094 en la copia de enero–febrero) de la
consulta de referencia más cara (145.514). Un `Nested Loop` sin condición no
se distingue de uno legítimo con índice en el nodo interior; el coste sí.

Invariantes:
- El coste del planificador no es tiempo (su documentación lo dice): el máximo
  es generoso y el `statement_timeout` del rol sigue siendo el único reloj.
- `coste_maximo = 0` apaga la puerta: todo pasa y se devuelve el coste.
- Un plan sin `Total Cost` en la raíz no es un plan de PostgreSQL: lanza, no calla.
"""

#: 70 veces la consulta de referencia más cara medida y 7 veces menos que el
#: producto cartesiano más barato (diseño 2026-10-09-unidad-g1-guardrails-chat §1).
COSTE_MAXIMO = 10_000_000.0


class PlanIlegible(Exception):
    """El `EXPLAIN` no trae un `Total Cost` en la raíz."""


class DemasiadoCara(Exception):
    """El coste estimado pasa del máximo; `coste` y `coste_maximo` son las dos cifras."""

    def __init__(self, coste: float, coste_maximo: float):
        super().__init__(f"la consulta es demasiado cara (coste estimado {coste:.0f},"
                         f" el máximo es {coste_maximo:.0f})")
        self.coste = coste
        self.coste_maximo = coste_maximo


def revisar(plan, coste_maximo: float = COSTE_MAXIMO) -> float:
    """El `Total Cost` de la raíz de `plan`; lanza `DemasiadoCara` si pasa de
    `coste_maximo` (salvo con `coste_maximo` 0) y `PlanIlegible` si no lo hay."""
    try:
        coste = float(plan[0]["Plan"]["Total Cost"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise PlanIlegible("el plan no trae Total Cost en la raíz") from exc
    if coste_maximo and coste > coste_maximo:
        raise DemasiadoCara(coste, coste_maximo)
    return coste
