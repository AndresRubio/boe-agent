"""Ataduras de texto de `migraciones/0025_metricas_nif_adjudicatario.sql`
(unidad P7b, criterios P7b-C3..C5 del diseño
`2026-09-24-unidad-p7b-nif-adjudicatario-design.md`).

`0025` re-crea dos vistas de `0019` y sólo cambia una cosa: el NIF del
adjudicatario se lee como `upper(nif_adjudicatario)`, la identidad que ya
usan la ficha (DF1-4) y `buscar_adjudicatarios` (`0024`). Se ata lo que se
promete:

- **`0025` define cada una de las dos vistas, y las posteriores sólo la
  re-crean en `0029`**, y sólo lleva dos `CREATE OR REPLACE VIEW`;
- **deshacer el `upper()` da el cuerpo de `0019` carácter por carácter**:
  ninguna otra columna, filtro ni espacio se ha movido;
- **las guardas de P7 valen también aquí**: ningún predicado de cobertura y
  `libro` primero en toda rama.

Sin base de datos: no lleva `db`.
"""

import re

from tests.apoyo.migracion_texto import (
    RAIZ,
    cuerpo_de_vista,
    sin_comentarios,
    ultima_que_define_vista,
)
from tests.db.test_metricas_texto import PROHIBIDOS

MIGRACION = RAIZ / "migraciones" / "0025_metricas_nif_adjudicatario.sql"
ANTERIOR = RAIZ / "migraciones" / "0019_metricas.sql"
VISTAS = ("v_metrica_concentracion_organo", "v_metrica_solapamiento")


def _sql() -> str:
    return sin_comentarios(MIGRACION.read_text(encoding="utf-8"))


class TestSoloReCreaLasDos:
    def test_define_cada_una_y_las_posteriores_solo_hasta_0029(self):
        # Fue la última en definirlas hasta `0029` (S9c, 2026-10-01), que las
        # re-crea para que el dinero de un lote compartido cuente una vez; su
        # cuerpo es el de aquí con los cambios que ata
        # `tests/db/test_varios_adjudicatarios_texto.py`. Lo que se ata aquí
        # ya no es que sea la última sino que las define, y que ninguna otra
        # migración posterior las toca sin pasar por esa atadura.
        sql = MIGRACION.read_text(encoding="utf-8")
        for vista in VISTAS:
            assert cuerpo_de_vista(sql, vista), vista
            marca = re.compile(rf"CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+{vista}\b", re.IGNORECASE)
            posteriores = [
                p.name for p in sorted((RAIZ / "migraciones").glob("*.sql"))
                if p.name > MIGRACION.name
                and marca.search(sin_comentarios(p.read_text(encoding="utf-8")))
            ]
            assert posteriores == ["0029_varios_adjudicatarios.sql"], vista
            assert ultima_que_define_vista(vista).name == "0029_varios_adjudicatarios.sql"

    def test_dos_create_or_replace_view_y_nada_mas(self):
        # La lista de palabras clave no cubre una sentencia que no las usa:
        # `COMMENT ON VIEW ...;`, `GRANT SELECT ON ... TO public;` o
        # `SET search_path = public;` no llevan ninguna de las prohibidas y
        # dejaban este test en verde. Contar los `;` tampoco basta: psycopg
        # ejecuta la cadena entera y no exige un `;` final, así que añadir
        # una tercera sentencia SIN `;` de cierre deja el recuento de `;`
        # en 2 y el test en verde. `0025` no tiene ningún `;` dentro de una
        # cadena literal (las dos únicas, `'contratos'`, no llevan
        # ninguno), así que partir por `;` y contar los trozos no vacíos es
        # seguro y ata lo que ni la lista de palabras ni el recuento de
        # `;` pueden: exactamente dos sentencias, ni una más aunque la
        # tercera no lleve `;` final ni una palabra prohibida.
        sql = _sql()
        assert len(re.findall(r"\bCREATE\s+OR\s+REPLACE\s+VIEW\b", sql, re.IGNORECASE)) == 2
        assert len(re.findall(r"\bCREATE\b", sql, re.IGNORECASE)) == 2
        assert len([s for s in sql.split(";") if s.strip()]) == 2
        for palabra in ("TABLE", "FUNCTION", "INSERT", "UPDATE", "DELETE", "DROP",
                        "ALTER", "TRUNCATE"):
            assert not re.search(rf"\b{palabra}\b", sql, re.IGNORECASE), palabra


class TestSoloCambiaElUpper:
    def test_deshacer_el_upper_da_el_cuerpo_de_0019(self):
        nuevo = MIGRACION.read_text(encoding="utf-8")
        viejo = ANTERIOR.read_text(encoding="utf-8")
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(nuevo, vista)
            assert "upper(nif_adjudicatario)" in cuerpo, vista
            assert cuerpo.replace("upper(nif_adjudicatario)", "nif_adjudicatario") == (
                cuerpo_de_vista(viejo, vista)
            ), vista

    def test_ningun_nif_adjudicatario_queda_sin_upper(self):
        # Mutación: quitar un solo `upper()` -> un `nif_adjudicatario`
        # desnudo nombra al adjudicatario. `adjudicatario_sin_clave` no
        # cuenta: es otra columna.
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(MIGRACION.read_text(encoding="utf-8"), vista)
            desnudos = re.findall(r"(?<!upper\()\bnif_adjudicatario\b", cuerpo)
            assert desnudos == [], vista


class TestLasGuardasDeP7:
    def test_ningun_predicado_de_cobertura(self):
        sql = _sql()
        for nombre, patron in PROHIBIDOS.items():
            assert re.search(patron, sql, flags=re.IGNORECASE) is None, nombre

    def test_libro_es_la_primera_columna(self):
        for vista in VISTAS:
            cuerpo = cuerpo_de_vista(MIGRACION.read_text(encoding="utf-8"), vista)
            assert re.match(
                r"\s*AS\s+SELECT\s+'contratos'(::text)?\s+AS\s+libro\s*,",
                cuerpo, flags=re.IGNORECASE,
            ), vista
