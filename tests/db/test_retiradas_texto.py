"""Ataduras de texto de `migraciones/0022_retiradas.sql` (D6-3, compañeras
de lo retirado): sólo re-crea `v_cobertura`, no borra ni reescribe nada, y el
cuerpo de la vista en `0021` es, carácter por carácter, el principio del de
`0022`.
"""

from __future__ import annotations

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
)

MIGRACION = RAIZ / "migraciones" / "0022_retiradas.sql"
ANTERIOR = RAIZ / "migraciones" / "0021_cola_de_trabajo.sql"
FIGURAS = ("registros retirados", "dinero retirado")


def _crudo(ruta):
    return ruta.read_text(encoding="utf-8")


class TestLaMigracionSoloAnade:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_ni_delete_ni_update_ni_truncate_ni_drop_ni_tabla(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        for palabra in ("DELETE", "UPDATE", "TRUNCATE", "DROP", "CREATE TABLE", "ALTER"):
            assert not re.search(rf"\b{palabra}\b", sql, flags=re.IGNORECASE), (
                f"`0022` contiene {palabra}: sólo re-crea `v_cobertura`"
            )

    def test_0022_define_v_cobertura(self):
        # Fue la última en definirla hasta `0023` (descartes vigentes, S8b);
        # lo que se ata aquí es que la define, no que sea la última.
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")

    def test_el_cuerpo_de_0021_es_el_principio_del_de_0022_caracter_a_caracter(self):
        anterior = cuerpo_de_vista(_crudo(ANTERIOR), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert nueva.startswith(anterior), (
            "el cuerpo de `v_cobertura` en `0022` no empieza por el de `0021`: "
            "una fila anterior cambió, y las cifras de cobertura tienen UNA definición"
        )

    def test_lo_anadido_son_las_cuatro_filas_y_nada_mas(self):
        anterior = cuerpo_de_vista(_crudo(ANTERIOR), "v_cobertura").rstrip()
        resto = sin_comentarios(cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")[len(anterior):])
        for libro in ("'concesiones'", "'contratos'"):
            for figura in FIGURAS:
                assert f"SELECT {libro}, '{figura}'" in resto, (libro, figura)
        assert resto.count("UNION ALL") == 4
        # El dinero de concesiones es `ayuda_equivalente`, nunca `importe` (0007).
        assert "importe)" not in resto and "sum(importe " not in resto
