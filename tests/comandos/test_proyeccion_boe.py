"""El conductor de la unidad 8: L0 de documentos -> L1 de contratos.

Sin red: lee lo que `l0_documentos` almacenó. La fixtura entra por el mismo
camino que la usaría un día real.
"""

from __future__ import annotations

import glob

import pytest

from boe_agent.comandos import proyeccion_boe
from boe_agent.db import contratos, documentos_integros as docs
from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, aplicar

pytestmark = pytest.mark.db

VENTANA = "2025-03-12"


@pytest.fixture
def conn(conexion_bd):
    aplicar(conexion_bd, DIRECTORIO_POR_DEFECTO)
    return conexion_bd


def _cargar_l0(conn, cuantos: int | None = None, transformar=None) -> int:
    """Mete los anuncios de la fixtura en L0, como haría la unidad 7."""
    import json

    # Del manifiesto, no de un `glob` por prefijo: `BOE-B-2025-8*` cargaba 43
    # de los 46 del día -- 9001 y 9002 se caían en silencio-- y el test seguía
    # en verde porque nada afirmaba cuántos tenían que entrar.
    manifiesto = json.loads(
        open("tests/fixtures/boe/manifiesto.json", encoding="utf-8").read()
    )
    n = 0
    for identificador in manifiesto[VENTANA]["guardados"]:
        ruta = f"tests/fixtures/boe/anuncios/{identificador}.xml"
        texto = open(ruta, encoding="utf-8").read()
        if transformar is not None:
            texto = transformar(identificador, texto)
        docs.guardar_documento(
            conn, fuente=docs.FUENTE_BOE, endpoint=docs.ENDPOINT_ANUNCIO,
            ventana=VENTANA, documento_id=identificador, contenido=texto,
            source_url=f"https://www.boe.es/diario_boe/xml.php?id={identificador}",
        )
        n += 1
        if cuantos is not None and n >= cuantos:
            break
    return n


class TestUnDiaEntero:
    def test_proyecta_los_contratos_de_las_formalizaciones(self, conn):
        _cargar_l0(conn)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert r.contratos > 0
        assert r.cuarentenados == 0
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM contrato WHERE valid_to IS NULL")
            assert cur.fetchone()[0] == r.contratos

    def test_las_licitaciones_se_cuentan_y_no_se_cuarentenan(self, conn):
        # No adjudican, y eso es legítimo: no son un defecto ni un contrato.
        _cargar_l0(conn)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert r.sin_adjudicacion > 0
        assert r.documentos == r.formalizaciones + r.sin_adjudicacion

    def test_todas_las_formalizaciones_rinden_al_menos_un_contrato(self, conn):
        # El criterio del §8, dicho como número y no como impresión.
        _cargar_l0(conn)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert r.formalizaciones > 0
        assert r.contratos >= r.formalizaciones


class TestReejecutar:
    def test_la_segunda_pasada_no_escribe_nada(self, conn):
        _cargar_l0(conn)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            antes = cur.fetchone()
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), max(ingested_at) FROM contrato")
            assert cur.fetchone() == antes
        assert r.sin_cambios == r.contratos


class TestLoQueNoSeEntiendeNoSePierde:
    def test_una_cabecera_desconocida_cuarentena_y_no_cae(self, conn):
        def romper(identificador, texto):
            if identificador == "BOE-B-2025-8960":
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        r = proyeccion_boe.proyectar_ventana(conn, VENTANA)
        assert r.cuarentenados == 1
        pendientes = contratos.cuarentena_pendiente(conn, VENTANA)
        assert [p[0] for p in pendientes] == ["BOE-B-2025-8960"]
        # Y el resto del día se proyectó igual: una anomalía no aborta el día.
        assert r.contratos > 0

    def test_la_cuarentena_se_puede_reprocesar_sin_red(self, conn):
        # Guarda las coordenadas de L0, así que los bytes se vuelven a leer
        # de disco. La unidad 4 fijó esto para BDNS; aquí vale igual.
        def romper(identificador, texto):
            return texto.replace("Adjudicatarios", "Agraciados")

        _cargar_l0(conn, cuantos=5, transformar=romper)
        proyeccion_boe.proyectar_ventana(conn, VENTANA)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.documento_id FROM contrato_cuarentena c"
                " JOIN l0_documentos d ON d.documento_id = c.documento_id"
                "  AND d.ventana = c.ventana AND d.fetched_at = c.fetched_at"
                " WHERE c.resuelta_en IS NULL"
            )
            # Cada cuarentena empareja con la observación exacta que la causó.
            assert len(cur.fetchall()) >= 1


class TestUnaVentanaVaciaEsUnError:
    def test_proyectar_una_ventana_sin_documentos_levanta(self, conn):
        # Cuarto invariante. Devolver ceros diría "ese día no tuvo contratos",
        # que es distinto de "ese día no se ha recogido".
        with pytest.raises(proyeccion_boe.VentanaSinDocumentos):
            proyeccion_boe.proyectar_ventana(conn, "2099-01-01")


class TestLaLineaDeOrdenes:
    """`_main` no lo cubría ningún test, y llevaba un defecto por eso: usaba
    la conexión **después** de cerrarla en el `finally` para nombrar las
    cuarentenas. Sólo se ejecuta cuando hay alguna, que es el camino que nadie
    recorre en verde."""

    def _correr(self, conn, monkeypatch, capsys, ventana=VENTANA):
        monkeypatch.setattr(proyeccion_boe, "conectar", lambda: conn)
        monkeypatch.setattr(proyeccion_boe, "aplicar", lambda *a, **k: None)
        monkeypatch.setattr(proyeccion_boe.sys, "argv",
                            ["proyeccion_boe", ventana])
        codigo = 0
        try:
            proyeccion_boe._main()
        except SystemExit as exc:
            codigo = exc.code
        return codigo, capsys.readouterr()

    def test_un_dia_limpio_sale_0_y_nombra_las_dos_cifras(self, conn, monkeypatch, capsys):
        _cargar_l0(conn)
        codigo, salida = self._correr(conn, monkeypatch, capsys)
        assert codigo == 0
        assert "formalizaciones" in salida.out
        assert "contratos proyectados" in salida.out

    def test_un_dia_con_cuarentena_sale_1_y_nombra_cual(self, conn, monkeypatch, capsys):
        def romper(identificador, texto):
            if identificador == "BOE-B-2025-8960":
                return texto.replace("Adjudicatarios", "Agraciados")
            return texto

        _cargar_l0(conn, transformar=romper)
        codigo, salida = self._correr(conn, monkeypatch, capsys)
        assert codigo == 1
        # El identificador, no sólo el número: un número suelto no dice cuál
        # mirar, y es la mutación que este repositorio ha visto sobrevivir.
        assert "BOE-B-2025-8960" in salida.err
        assert "sin_adjudicatarios" in salida.err

    def test_una_ventana_sin_recoger_no_se_confunde_con_un_dia_sin_contratos(
        self, conn, monkeypatch, capsys
    ):
        with pytest.raises(VentanaSinDocumentosEsperada):
            self._correr(conn, monkeypatch, capsys, ventana="2099-01-01")


VentanaSinDocumentosEsperada = proyeccion_boe.VentanaSinDocumentos
