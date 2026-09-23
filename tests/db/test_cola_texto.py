"""Ataduras de texto de `migraciones/0021_cola_de_trabajo.sql` (unidad O1,
criterio O1-C8 del diseño `2026-09-23-unidad-o1-cola-design.md`).

Dos promesas que el comportamiento solo no vigila bien:

- **`0021` no borra ni reescribe nada**: ni `DELETE`, ni `UPDATE`, ni
  `TRUNCATE`, ni `DROP`. La cola es la única tabla de la casa que se
  actualiza en su sitio, pero eso lo hace `db/cola.py` en tiempo de
  ejecución; la migración sólo crea;
- **las filas anteriores de `v_cobertura` no se tocan**: el cuerpo de la
  vista en `0020` es, carácter por carácter, el principio del de `0021`.
  `CREATE OR REPLACE VIEW` redefine la vista entera, así que una fila vieja
  cambiada aquí cambiaría una cifra ya publicada sin que ningún test de
  comportamiento de las filas nuevas lo notase.

Se lee el `.sql` sin comentarios (`tests/apoyo/migracion_texto.py`) donde se
busca SQL: la cabecera de `0021` nombra `UPDATE` al razonar por qué esta
tabla sí se actualiza en su sitio. Sin base de datos: no lleva `db`.
"""

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)

MIGRACION = RAIZ / "migraciones" / "0021_cola_de_trabajo.sql"
ANTERIOR = RAIZ / "migraciones" / "0020_companera_comprador.sql"

_MARCA = "CREATE OR REPLACE VIEW v_cobertura"


def _crudo(camino) -> str:
    return camino.read_text(encoding="utf-8")


def _vista_cruda(camino) -> str:
    """Desde `CREATE OR REPLACE VIEW v_cobertura` hasta el final del fichero,
    comentarios incluidos, sin el `;` final ni el blanco que lo sigue.

    Crudo a propósito: `0020` lleva comentarios DENTRO del cuerpo (uno con
    un `;`), y "carácter por carácter" incluye esos comentarios. La vista es
    lo último de los dos ficheros, así que su fin es el del fichero."""
    texto = _crudo(camino)
    assert texto.count(_MARCA) == 1, f"{camino.name}: se esperaba una sola {_MARCA!r}"
    cuerpo = texto[texto.index(_MARCA) :].rstrip()
    assert cuerpo.endswith(";"), f"{camino.name}: la vista no acaba en `;`"
    return cuerpo[:-1]


class TestSoloCrea:
    def test_la_migracion_existe(self):
        assert MIGRACION.is_file()

    def test_ni_delete_ni_update_ni_truncate_ni_drop(self):
        sql = sin_comentarios(_crudo(MIGRACION)).upper()
        for palabra in ("DELETE", "UPDATE", "TRUNCATE", "DROP"):
            assert not re.search(rf"\b{palabra}\b", sql), (
                f"`0021` contiene {palabra}: la migración de la cola sólo crea; "
                f"un día muerto se queda en `dead_letter`, nunca se borra"
            )

    def test_crea_la_tabla_y_su_indice(self):
        sql = sin_comentarios(_crudo(MIGRACION))
        assert re.search(r"\bCREATE\s+TABLE\s+cola_de_trabajo\b", sql)
        assert re.search(r"\bCREATE\s+INDEX\s+cola_de_trabajo_reclamable_idx\b", sql)


class TestLasFilasAnterioresDeVCoberturaNoSeTocan:
    def test_0021_define_v_cobertura(self):
        # Fue la última en definirla hasta `0022` (lo retirado, D6-3); lo que
        # se ata aquí es que la define, no que sea la última.
        assert cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")

    def test_el_cuerpo_de_0020_es_el_principio_del_de_0021_caracter_a_caracter(self):
        anterior, nueva = _vista_cruda(ANTERIOR), _vista_cruda(MIGRACION)
        assert nueva.startswith(anterior), (
            "el cuerpo de `v_cobertura` en `0021` no empieza por el de `0020` "
            "carácter por carácter: una fila anterior (o su comentario) ha "
            "cambiado. Las filas nuevas van DETRÁS, con su propio `UNION ALL`"
        )
        assert len(nueva) > len(anterior)

    def test_tambien_sin_comentarios(self):
        # La misma promesa sobre el SQL solo: un cambio que sólo tocase
        # espacios de un comentario no la rompería, uno en una fila sí.
        anterior = cuerpo_de_vista(_crudo(ANTERIOR), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        assert nueva.startswith(anterior)

    def test_lo_que_se_anade_son_las_dos_filas_de_dead_letter(self):
        anterior = cuerpo_de_vista(_crudo(ANTERIOR), "v_cobertura").rstrip()
        nueva = cuerpo_de_vista(_crudo(MIGRACION), "v_cobertura")
        anadido = nueva[len(anterior) :]
        figuras = re.findall(
            r"SELECT\s+'(concesiones|contratos)',\s*'([^']*)'", anadido
        )
        assert figuras == [
            ("concesiones", "dias en dead_letter"),
            ("contratos", "dias en dead_letter"),
        ]
        assert anadido.count("UNION ALL") == 2
