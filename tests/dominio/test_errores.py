"""Las tres unidades comparten una base de excepción común.

Ver docs/superpowers/specs/ingestion/09-orquestacion.md.
"""

import pytest

from boe_agent.db.migraciones import MigracionAlterada
from boe_agent.db.taxonomias import LoteConIdDuplicado, LoteVacio
from boe_agent.dominio.errores import ErrorIngesta, ParadaDura
from boe_agent.red.cliente import (
    AusenciaEsperada,
    BloqueoWAF,
    Cliente,
    ErrorFuente,
    RespuestaInvalida,
)

#: Una de cada jerarquía: cliente HTTP, ejecutor de migraciones y carga de
#: taxonomías.
FALLOS_DE_INGESTA = [
    BloqueoWAF,
    AusenciaEsperada,
    RespuestaInvalida,
    ErrorFuente,
    MigracionAlterada,
    LoteConIdDuplicado,
    LoteVacio,
]


class TestBaseComun:
    @pytest.mark.parametrize(
        "excepcion", FALLOS_DE_INGESTA, ids=lambda e: e.__name__
    )
    def test_un_solo_except_captura_los_fallos_de_las_tres_unidades(self, excepcion):
        """El orquestador de la fase 2 necesita poder escribir un `except`
        para "un fallo de ingesta esperado". Eran tres jerarquías sin
        relación entre sí, así que hacían falta tres."""
        with pytest.raises(ErrorIngesta):
            raise excepcion("fallo de prueba")

    def test_las_jerarquias_previas_siguen_en_pie(self):
        """Esto es un ensanchamiento, no un renombrado: cada excepción
        conserva su nombre y su lugar, y todo `except` que ya existiera
        sigue capturando lo mismo que capturaba."""
        assert issubclass(BloqueoWAF, ErrorFuente)
        assert issubclass(AusenciaEsperada, ErrorFuente)
        assert issubclass(RespuestaInvalida, ErrorFuente)

    def test_un_error_de_uso_de_la_api_no_es_un_fallo_de_ingesta(self):
        """`reintentos=0` (como `autocommit=True` en `aplicar` y en
        `cargar`) es un bug del llamante, no una condición de la fuente.
        No debe colarse en el `except ErrorIngesta` del orquestador: no es
        algo de lo que informar, es algo que arreglar."""
        with pytest.raises(ValueError) as exc:
            Cliente(reintentos=0)

        assert not isinstance(exc.value, ErrorIngesta)


class TestParadaDura:
    def test_es_un_fallo_de_ingesta_y_no_de_la_fuente(self):
        """Diseño T1 §2.4. Una parada dura describe un bug nuestro: sigue
        siendo un `ErrorIngesta`, así que ningún `except` que ya existe cambia,
        y no es un `ErrorFuente`, porque la fuente no tiene nada que ver."""
        assert issubclass(ParadaDura, ErrorIngesta)
        assert not issubclass(ParadaDura, ErrorFuente)
        assert not issubclass(ErrorFuente, ParadaDura)
