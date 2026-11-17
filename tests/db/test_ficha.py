"""Tests de `boe_agent.db.ficha`: la ficha de una entidad, leída en una sola
instantánea. Criterios F1-C3 (los datos), C4, C5, C6, C7 (los datos) y C13
del diseño (`docs/superpowers/specs/2026-09-23-unidad-f1-ficha-design.md`
§2.3, §5). Criterios P3b-C9, C10, C11 y C12 (los datos) del diseño de P3b
(`docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
§2.3, §5) en `TestPorNombreEnLosDosLibros`; la mitad de P3b-C8 que toca a la
ficha (un NIF se resuelve sin consultar) es
`TestResolver::test_un_nif_no_consulta_nada`.

## La población

Todo sembrado, nada copiado de 5433: en la base de desarrollo ninguna
entidad está en los dos libros, así que "dos totales y ninguna suma" sólo es
falsable sobre filas sembradas. Cada entidad sembrada lleva su propio
`id_persona`: con uno compartido, `proyectar_entidades` repartiría las filas
sin NIF entre NIF distintos y el test mediría otra cosa. Las siembras se
CONFIRMAN antes de leer, porque `leer_varias` rechaza una transacción abierta.

Las cantidades son distintivas a propósito (1234.56, 7000.00) para que su
suma, 8234.56, no pueda aparecer por casualidad.
"""

from decimal import Decimal

import pytest

from boe_agent.db import entidades, ficha
from boe_agent.dominio.entrada_ficha import Nif, Texto
from tests.db.test_vistas import (
    _sembrar_concesiones,
    _sembrar_contratos,
    _sembrar_observacion_boe,
    _sembrar_ventana_barrida,
)

pytestmark = pytest.mark.db

NIF_AMBOS = "A08435356"  # concesiones y contratos
NIF_SOLO_BOE = "A78053147"  # sólo contratos, sin fila en entidad
NIF_OTRA = "B12345674"


def _concesion(i: int, **cambios) -> dict:
    """Una concesión vigente con id, hashes y cod propios: `_sembrar_concesiones`
    numera desde 0 en cada llamada, así que la numeración va aquí."""
    base = {
        "id": 910_000 + i,
        "cod_concesion": f"F{910_000 + i}",
        "content_hash": f"{910_000 + i:064x}",
        "fila_hash": f"{910_000 + i:064x}",
    }
    base.update(cambios)
    return base


def _contrato(i: int, **cambios) -> dict:
    base = {"documento_id": f"BOE-B-2025-{91_000 + i}", "fila_hash": f"{91_000 + i:064x}"}
    base.update(cambios)
    return base


@pytest.fixture
def conn(conexion_migrada):
    return conexion_migrada


@pytest.fixture
def sembrada(conn):
    """Una entidad en los dos libros, otra sólo en concesiones, un contrato
    con el NIF en minúsculas y una entidad `idp:` sin NIF."""
    _sembrar_concesiones(
        conn,
        [
            _concesion(0, nif_beneficiario=NIF_AMBOS, id_persona=1001,
                       beneficiario_raw=f"{NIF_AMBOS} EMPRESA DE PRUEBA SA",
                       ayuda_equivalente=Decimal("1000.00"), importe=Decimal("1000.00"),
                       nivel1="ESTADO", nivel2="MINISTERIO A", nivel3="DG A",
                       id_convocatoria=11, convocatoria="CONVOCATORIA ONCE",
                       fecha_concesion="2025-01-10"),
            _concesion(1, nif_beneficiario=NIF_AMBOS, id_persona=1001,
                       beneficiario_raw=f"{NIF_AMBOS} EMPRESA DE PRUEBA SA",
                       ayuda_equivalente=Decimal("234.56"), importe=Decimal("234.56"),
                       nivel1="LOCAL", nivel2="AYUNTAMIENTO B", nivel3="AYUNTAMIENTO B",
                       id_convocatoria=12, convocatoria="CONVOCATORIA DOCE",
                       fecha_concesion="2025-01-20"),
            _concesion(2, nif_beneficiario=NIF_OTRA, id_persona=1002,
                       beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                       ayuda_equivalente=Decimal("50.00"), importe=Decimal("50.00")),
            _concesion(3, nif_beneficiario=None, id_persona=1003,
                       beneficiario_raw="ASOCIACION SIN NIF",
                       ayuda_equivalente=Decimal("75.00"), importe=Decimal("75.00")),
        ],
    )
    _sembrar_contratos(
        conn,
        [
            _contrato(0, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="EMPRESA DE PRUEBA, S.A.",
                      importe_adjudicacion=Decimal("4000.00"), lote="1"),
            _contrato(1, nif_adjudicatario=NIF_AMBOS.lower(), adjudicatario_raw="Empresa de Prueba SA",
                      importe_adjudicacion=Decimal("3000.00"), lote=None),
            _contrato(2, nif_adjudicatario=NIF_SOLO_BOE, adjudicatario_raw="SOLO BOE, S.A.U",
                      importe_adjudicacion=Decimal("2157000.00")),
        ],
    )
    entidades.proyectar_entidades(conn)
    conn.commit()
    return conn


class TestDosTotalesNuncaUnaSuma:
    def test_cada_libro_trae_su_total(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (2, Decimal("1234.56"))
        assert (f.contratos.n, f.contratos.importe_propio) == (2, Decimal("7000.00"))

    def test_ningun_campo_guarda_la_suma(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        suma = Decimal("8234.56")

        def valores(objeto):
            if hasattr(objeto, "__dataclass_fields__"):
                for nombre in objeto.__dataclass_fields__:
                    yield from valores(getattr(objeto, nombre))
            elif isinstance(objeto, tuple):
                for v in objeto:
                    yield from valores(v)
            else:
                yield objeto

        assert suma not in list(valores(f))


class TestResolver:
    def test_un_nif_no_consulta_nada(self):
        assert ficha.resolver(None, Nif("Q2866001G")) == ficha.Unica("nif:Q2866001G")

    def test_cero_una_y_varias(self, sembrada):
        assert ficha.resolver(sembrada, Texto("zorzalera")) == ficha.Ninguna()
        assert ficha.resolver(sembrada, Texto("otra entidad")) == ficha.Unica(f"nif:{NIF_OTRA}")

    def test_varias_nunca_elige(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=2000 + i,
                           beneficiario_raw=f"{nif} FUNDACION ZORZALERA {i}")
                for i, nif in enumerate(["A08435356", "B12345674", "Q2866001G"])
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("zorzalera"))
        assert isinstance(r, ficha.Candidatas)
        assert r.total == 3 and len(r.filas) == 3
        assert {fila[0] for fila in r.filas} == {"nif:A08435356", "nif:B12345674", "nif:Q2866001G"}
        assert all(len(fila) == 6 for fila in r.filas)

    def test_mas_de_veinte_se_cortan_y_la_cuenta_es_la_verdadera(self, conn):
        nifs = [f"B{n:07d}{'ABCDEFGHIJ'[n % 10]}" for n in range(1_000_000, 1_000_025)]
        _sembrar_concesiones(
            conn,
            [
                _concesion(i, nif_beneficiario=nif, id_persona=3000 + i,
                           beneficiario_raw=f"{nif} COOPERATIVA ZORZALERA")
                for i, nif in enumerate(nifs)
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("zorzalera"))
        assert r.total == 25 and len(r.filas) == ficha.MAXIMO_CANDIDATAS == 20


class TestUnaEntidadSinNif:
    def test_no_aplica_y_no_consulta_contratos(self, sembrada, monkeypatch):
        vistas = []
        original = ficha.leer_varias

        def espia(conn, *, tablas, consultas):
            vistas.extend(consultas.keys())
            return original(conn, tablas=tablas, consultas=consultas)

        monkeypatch.setattr(ficha, "leer_varias", espia)
        f = ficha.leer_ficha(sembrada, "idp:1003")
        assert f.contratos == ficha.NoAplica()
        assert f.concesiones.n == 1
        assert not any(nombre.startswith("contratos") or nombre == "grafias_boe" for nombre in vistas)


class TestContratos:
    def test_un_nif_en_minusculas_en_el_boe_aparece(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert {fila[0] for fila in f.contratos.por_anuncio} == {"BOE-B-2025-91000", "BOE-B-2025-91001"}

    def test_solo_contratos_tiene_ficha(self, sembrada):
        assert ficha.resolver(sembrada, Nif(NIF_SOLO_BOE)) == ficha.Unica(f"nif:{NIF_SOLO_BOE}")
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_SOLO_BOE}")
        assert f.cabecera == ficha.Cabecera(f"nif:{NIF_SOLO_BOE}", None, None)
        assert f.concesiones.n == 0
        assert (f.contratos.n, f.contratos.importe_propio) == (1, Decimal("2157000.00"))
        assert f.grafias_boe == (("SOLO BOE, S.A.U", 1),)
        assert not f.vacia

    def test_ningun_libro(self, sembrada):
        assert ficha.leer_ficha(sembrada, "nif:Q2866001G").vacia


class TestUnLoteCompartido:
    """S9c (DS9c-2, diseño §2.2). La ficha de un NIF con un lote suyo y un
    lote compartido: `n` cuenta las dos adjudicaciones, el dinero es sólo el
    del lote que ganó solo (`importe_propio`), y el del compartido va en
    `compartidos` con el `importe_lote` del lote entero, que no se suma al
    suyo.

    Cifras distintivas: 500.00 propio y 9000.00 compartido; 9500.00 es lo
    que saldría si la ficha sumara `importe_adjudicacion` por fila."""

    NIF_SOCIO = NIF_OTRA

    @pytest.fixture
    def con_un_lote_compartido(self, conn):
        _sembrar_contratos(
            conn,
            [
                _contrato(0, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="EMPRESA DE PRUEBA, S.A.",
                          importe_adjudicacion=Decimal("500.00"), lote="1",
                          nif_organo="Q2826000H", organo_raw="ORGANO UNO"),
                _contrato(1, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="EMPRESA DE PRUEBA, S.A.",
                          importe_adjudicacion=Decimal("9000.00"), lote="1",
                          nif_organo="Q2801660H", organo_raw="ORGANO DOS"),
                _contrato(1, nif_adjudicatario=self.NIF_SOCIO, adjudicatario_raw="SOCIO, S.L.",
                          importe_adjudicacion=Decimal("9000.00"), lote="1",
                          nif_organo="Q2801660H", organo_raw="ORGANO DOS",
                          fila_hash=f"{91_099:064x}"),
            ],
        )
        conn.commit()
        return conn

    def test_n_cuenta_cada_adjudicacion_y_el_dinero_es_el_propio(self, con_un_lote_compartido):
        f = ficha.leer_ficha(con_un_lote_compartido, f"nif:{NIF_AMBOS}")
        assert (f.contratos.n, f.contratos.anuncios) == (2, 2)
        assert f.contratos.importe_propio == Decimal("500.00")

    def test_el_lote_compartido_va_aparte_con_el_importe_del_lote(self, con_un_lote_compartido):
        f = ficha.leer_ficha(con_un_lote_compartido, f"nif:{NIF_AMBOS}")
        assert f.contratos.compartidos == (("BOE-B-2025-91001", "1", 2, Decimal("9000.00")),)

    def test_el_socio_ve_el_mismo_lote_y_no_tiene_dinero_propio(self, con_un_lote_compartido):
        f = ficha.leer_ficha(con_un_lote_compartido, f"nif:{self.NIF_SOCIO}")
        assert (f.contratos.n, f.contratos.importe_propio) == (1, Decimal("0"))
        assert f.contratos.compartidos == (("BOE-B-2025-91001", "1", 2, Decimal("9000.00")),)

    def test_el_dinero_propio_ordena_primero_y_el_nulo_el_ultimo(self, con_un_lote_compartido):
        # `ORDER BY ... DESC` pone los `NULL` primero por defecto: sin
        # `NULLS LAST` el lote compartido encabezaría las dos listas.
        f = ficha.leer_ficha(con_un_lote_compartido, f"nif:{NIF_AMBOS}")
        assert [(fila[0], fila[2]) for fila in f.contratos.por_anuncio] == [
            ("BOE-B-2025-91000", Decimal("500.00")),
            ("BOE-B-2025-91001", None),
        ]
        assert [(fila[0], fila[3]) for fila in f.contratos.por_organo] == [
            ("Q2826000H", Decimal("500.00")),
            ("Q2801660H", None),
        ]

    def test_sin_lotes_compartidos_el_bloque_esta_vacio(self, sembrada):
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert f.contratos.compartidos == ()


class TestLasConcesionesSonLasDeLaDimension:
    def test_una_fila_sin_nif_con_el_id_persona_de_un_nif_es_de_ese_nif(self, conn):
        _sembrar_concesiones(
            conn,
            [
                _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4001,
                           beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("10.00"), importe=Decimal("10.00")),
                _concesion(1, nif_beneficiario=None, id_persona=4001,
                           beneficiario_raw="OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("5.00"), importe=Decimal("5.00")),
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        f = ficha.leer_ficha(conn, f"nif:{NIF_OTRA}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (2, Decimal("15.00"))

    def test_una_fila_sin_nif_es_del_nif_que_la_dimension_ya_guardaba(self, conn):
        # La tercera rama de la regla: el NIF que casaba el `id_persona` ya
        # no está en `concesion` vigente, pero la dimensión lo guarda
        # ("una clave publicada no se desaprende"), así que la fila sin NIF
        # sigue siendo de `nif:`, no de `idp:`.
        _sembrar_concesiones(
            conn,
            [
                _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4101,
                           beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("10.00"), importe=Decimal("10.00")),
                _concesion(1, nif_beneficiario=None, id_persona=4101,
                           beneficiario_raw="OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("5.00"), importe=Decimal("5.00")),
                # Lastre: sin él, retirar una de dos filas es perder la mitad
                # de los recuentos y `DimensionMenguada` (umbral 80 %) no
                # dejaría proyectar la segunda vez.
                *(
                    _concesion(2 + i, nif_beneficiario=f"B{4_200_000 + i:07d}A",
                               id_persona=4200 + i,
                               beneficiario_raw=f"B{4_200_000 + i:07d}A LASTRE {i}")
                    for i in range(10)
                ),
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        conn.execute("UPDATE concesion SET valid_to = now() WHERE id = %s", (910_000,))
        with pytest.warns(entidades.EntidadHundida):  # 1 de sus 2 filas se retira
            entidades.proyectar_entidades(conn)
        conn.commit()
        f = ficha.leer_ficha(conn, f"nif:{NIF_OTRA}")
        assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (1, Decimal("5.00"))
        assert ficha.leer_ficha(conn, "idp:4101").concesiones.n == 0

    def test_bajo_deriva_nif_id_persona_la_ficha_y_la_dimension_se_separan(self, conn):
        """Límite conocido, fijado aquí para que no cambie en silencio (revisión
        de la tarea 3, 2026-09-23). Con `DerivaNifIdPersona` -- un NIF visto
        con dos `id_persona` -- la regla deja de coincidir con `_resolver`:
        la proyección 2 atribuye la fila sin NIF de `id_persona` 4305 a
        `nif:X` por la entidad ALMACENADA antes de escribir (que tenía 4305),
        y luego guarda en `nif:X` el menor, 4303. Después, ninguna fila de
        `entidad` ni de `concesion` vigente con NIF enlaza 4305 con X, así
        que el SQL de la ficha la da a `idp:4305`, una clave sin fila en
        `entidad`. La ficha de `nif:X` cuenta 1 donde sus `veces` suman 2.
        Ninguna consulta puede cerrarlo: el enlace viejo ya no está guardado."""
        _sembrar_concesiones(
            conn,
            [
                _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4305,
                           beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("10.00"), importe=Decimal("10.00")),
                _concesion(1, nif_beneficiario=None, id_persona=4305,
                           beneficiario_raw="OTRA ENTIDAD",
                           ayuda_equivalente=Decimal("5.00"), importe=Decimal("5.00")),
            ],
        )
        entidades.proyectar_entidades(conn)
        conn.commit()
        conn.execute("UPDATE concesion SET valid_to = now() WHERE id = %s", (910_000,))
        _sembrar_concesiones(
            conn,
            [_concesion(2, nif_beneficiario=NIF_OTRA, id_persona=4303,
                        beneficiario_raw=f"{NIF_OTRA} OTRA ENTIDAD",
                        ayuda_equivalente=Decimal("20.00"), importe=Decimal("20.00"))],
        )
        with pytest.warns(entidades.DerivaNifIdPersona, match="varios idPersona"):
            entidades.proyectar_entidades(conn)
        conn.commit()
        almacenada = conn.execute(
            "SELECT id_persona FROM entidad WHERE clave = %s", (f"nif:{NIF_OTRA}",)
        ).fetchone()
        veces = conn.execute(
            "SELECT sum(veces) FROM entidad_nombre WHERE entidad_clave = %s",
            (f"nif:{NIF_OTRA}",),
        ).fetchone()[0]
        conn.rollback()
        assert almacenada == (4303,) and veces == 2

        de_x = ficha.leer_ficha(conn, f"nif:{NIF_OTRA}")
        assert (de_x.concesiones.n, de_x.concesiones.ayuda_equivalente) == (1, Decimal("20.00"))
        de_idp = ficha.leer_ficha(conn, "idp:4305")
        assert de_idp.cabecera == ficha.Cabecera("idp:4305", None, None)
        assert (de_idp.concesiones.n, de_idp.concesiones.ayuda_equivalente) == (1, Decimal("5.00"))

    def test_la_cuenta_de_cada_ficha_es_la_suma_de_sus_veces(self, sembrada):
        # Una fila sin NIF con el `id_persona` de `NIF_OTRA`: sin ella, todas
        # las filas de `sembrada` son de la clave que filtrar por
        # `nif_beneficiario` ya da, y la igualdad no distinguiría la regla.
        _sembrar_concesiones(
            sembrada,
            [_concesion(10, nif_beneficiario=None, id_persona=1002,
                        beneficiario_raw="OTRA ENTIDAD SIN NIF")],
        )
        entidades.proyectar_entidades(sembrada)
        sembrada.commit()
        claves = [fila[0] for fila in sembrada.execute("SELECT clave FROM entidad").fetchall()]
        sembrada.rollback()
        assert claves
        for clave in claves:
            veces = sembrada.execute(
                "SELECT coalesce(sum(veces), 0) FROM entidad_nombre"
                " WHERE entidad_clave = %s AND fuente = %s",
                (clave, entidades.FUENTE),
            ).fetchone()[0]
            sembrada.rollback()
            assert ficha.leer_ficha(sembrada, clave).concesiones.n == veces, clave

    def test_cada_ficha_es_la_de_v_concesion_clave(self, sembrada):
        """La ficha lleva su copia SQL de la regla y `0046` (ALM-3) la escribe
        en `v_concesion_clave`, que leen las métricas: las dos dan a cada clave
        las mismas concesiones y el mismo dinero. La fila sin NIF con el
        `id_persona` de `NIF_OTRA` es la que distingue la regla de filtrar por
        `nif_beneficiario`."""
        _sembrar_concesiones(
            sembrada,
            [_concesion(10, nif_beneficiario=None, id_persona=1002,
                        beneficiario_raw="OTRA ENTIDAD SIN NIF",
                        ayuda_equivalente=Decimal("3.50"), importe=Decimal("3.50"))],
        )
        entidades.proyectar_entidades(sembrada)
        sembrada.commit()
        por_clave = sembrada.execute(
            "SELECT clave, count(*), sum(ayuda_equivalente) FROM v_concesion_clave"
            " GROUP BY clave").fetchall()
        sembrada.rollback()
        assert (f"nif:{NIF_OTRA}", 2, Decimal("53.50")) in por_clave
        for clave, n, euros in por_clave:
            f = ficha.leer_ficha(sembrada, clave)
            assert (f.concesiones.n, f.concesiones.ayuda_equivalente) == (n, euros), clave

    def test_grafias_concesiones_no_trae_una_grafia_del_boe(self, sembrada):
        # Nada del camino de escritura actual deja `fuente = 'boe'` en
        # `entidad_nombre` (revisión final): esta fila se siembra con un
        # INSERT directo para probar que `grafias_concesiones` la filtra,
        # no para describir cómo llega en producción.
        sembrada.execute(
            "INSERT INTO entidad_nombre (entidad_clave, nombre_raw, fuente, veces)"
            " VALUES (%s, %s, 'boe', 1)",
            (f"nif:{NIF_AMBOS}", "GRAFIA INTRUSA DEL BOE"),
        )
        sembrada.commit()
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert "GRAFIA INTRUSA DEL BOE" not in [nombre for nombre, _ in f.grafias_concesiones]


class TestLasCompanerasYElPeriodo:
    def test_toda_fila_sin_ventana_y_solo_ellas(self, sembrada):
        esperadas = sembrada.execute(
            "SELECT libro, figura, ventana, numerador, denominador, poblacion"
            " FROM v_cobertura WHERE ventana IS NULL ORDER BY libro, figura"
        ).fetchall()
        sembrada.rollback()
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert list(f.companeras) == esperadas
        assert {fila[0] for fila in f.companeras} == {"concesiones", "contratos"}

    def test_el_periodo_trae_las_dos_figuras_y_ninguna_otra_con_ventana(self, sembrada):
        # Sin ventanas sembradas `periodo` sale vacío y el test anterior
        # pasa sin mirar nada. Con una ventana barrida de enero y una
        # observación del BOE, las dos figuras tienen fila, y las concesiones
        # sembradas dan además filas con ventana de otras figuras que
        # `periodo` tiene que dejar fuera.
        _sembrar_ventana_barrida(sembrada, "2025-01-15", "2025-02-01T12:00:00Z")
        _sembrar_observacion_boe(
            sembrada, "2025-01-15", declarados=3, almacenados=3,
            observado_en="2025-01-15T10:00:00Z",
        )
        sembrada.commit()
        con_ventana = sembrada.execute(
            "SELECT libro, figura, ventana, numerador, denominador, poblacion"
            " FROM v_cobertura WHERE ventana IS NOT NULL ORDER BY libro, ventana, figura"
        ).fetchall()
        sembrada.rollback()
        f = ficha.leer_ficha(sembrada, f"nif:{NIF_AMBOS}")
        assert {fila[1] for fila in f.periodo} == set(ficha.FIGURAS_DE_PERIODO)
        assert sorted(f.periodo, key=repr) == sorted(
            (fila for fila in con_ventana if fila[1] in ficha.FIGURAS_DE_PERIODO), key=repr
        )
        assert any(fila[1] not in ficha.FIGURAS_DE_PERIODO for fila in con_ventana)


class TestPorNombreEnLosDosLibros:
    def test_solo_contratos_se_encuentra_por_su_nombre(self, sembrada):
        # P3b-C9. `SOLO BOE, S.A.U` sólo está en `contrato`. Mutación: el
        # resolver sin `buscar_adjudicatarios` -> `Ninguna`.
        assert ficha.resolver(sembrada, Texto("solo boe")) == ficha.Unica(f"nif:{NIF_SOLO_BOE}")

    def test_el_mismo_nif_en_los_dos_libros_es_una_clave(self, sembrada):
        # P3b-C10. `EMPRESA DE PRUEBA` casa con la entidad de `NIF_AMBOS` y con
        # sus dos contratos (uno con el NIF en minúsculas). Mutación: no
        # fundir por `clave` -> `Candidatas` con la misma clave dos veces.
        assert ficha.resolver(sembrada, Texto("empresa de prueba")) == ficha.Unica(
            f"nif:{NIF_AMBOS}"
        )

    def test_una_entidad_y_otro_adjudicatario_son_dos_candidatas(self, conn):
        # P3b-C11. A sólo en concesiones, B sólo en contratos, los dos
        # `ALCORNOQUE`. Mutaciones: elegir la primera -> `Unica`; ordenar por
        # la suma de las cuentas -> B primero (3 adjudicaciones > 1 vez).
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario=NIF_OTRA, id_persona=4001,
                       beneficiario_raw=f"{NIF_OTRA} FUNDACION ALCORNOQUE"),
        ])
        _sembrar_contratos(conn, [
            _contrato(10 + i, nif_adjudicatario=NIF_SOLO_BOE,
                      adjudicatario_raw="ALCORNOQUE OBRAS, S.A.")
            for i in range(3)
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("alcornoque"))
        assert isinstance(r, ficha.Candidatas) and r.total == 2
        assert r.filas == (
            (f"nif:{NIF_OTRA}", f"{NIF_OTRA} FUNDACION ALCORNOQUE", 1, 1, None, None),
            (f"nif:{NIF_SOLO_BOE}", "ALCORNOQUE OBRAS, S.A.", None, None, 1, 3),
        )

    def test_la_clave_en_los_dos_libros_lleva_las_dos_cuentas_por_separado(self, conn):
        # P3b-C10/C11: la fila fundida no suma: guarda cada libro en su sitio.
        _sembrar_concesiones(conn, [
            _concesion(0, nif_beneficiario=NIF_AMBOS, id_persona=4101,
                       beneficiario_raw=f"{NIF_AMBOS} ALCORNOQUE SA"),
            _concesion(1, nif_beneficiario=NIF_OTRA, id_persona=4102,
                       beneficiario_raw=f"{NIF_OTRA} ALCORNOQUE DOS"),
        ])
        _sembrar_contratos(conn, [
            _contrato(20, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="ALCORNOQUE, S.A."),
            _contrato(21, nif_adjudicatario=NIF_AMBOS, adjudicatario_raw="ALCORNOQUE, S.A."),
        ])
        entidades.proyectar_entidades(conn)
        conn.commit()
        r = ficha.resolver(conn, Texto("alcornoque"))
        fundida = next(f for f in r.filas if f[0] == f"nif:{NIF_AMBOS}")
        assert fundida[2:] == (1, 1, 1, 2)

    def test_lo_enmascarado_no_es_candidata_pero_se_cuenta(self, conn):
        # P3b-C12 (los datos). Mutación: contar como candidatas las filas sin
        # ficha -> `Candidatas`; no contarlas -> `sin_ficha == 0`.
        _sembrar_contratos(conn, [
            _contrato(30, nif_adjudicatario="****0891*", adjudicatario_raw="Alcornoque Garcia"),
            _contrato(31, nif_adjudicatario=None, adjudicatario_raw="Alcornoque Perez"),
        ])
        conn.commit()
        assert ficha.resolver(conn, Texto("alcornoque")) == ficha.Ninguna(sin_ficha=2)

        _sembrar_contratos(conn, [
            _contrato(32, nif_adjudicatario=NIF_SOLO_BOE, adjudicatario_raw="ALCORNOQUE, S.A."),
        ])
        conn.commit()
        assert ficha.resolver(conn, Texto("alcornoque")) == ficha.Unica(
            f"nif:{NIF_SOLO_BOE}", sin_ficha=2
        )
