"""La línea de frescura de `/` y `/cobertura` y la recarga de lo que la web lee al
arrancar, contra una base (T2c, diseño §12.2, §12.4)."""

import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from boe_agent.db import corridas
from boe_agent.db.conexion import conectar
from boe_agent.pregunta import esquema, flujo
from boe_agent.pregunta.traductor import Traduccion
from boe_agent.web import app as web_app
from boe_agent.web import frescura, recarga
from boe_agent.web.app import Configuracion, crear_app
from tests.apoyo.base_demo import aplicar_roles
from tests.db.test_corridas import _corrida, _registrar
from tests.pregunta.test_revision import LISTAS
from tests.web.conftest import lineas_de, partido
from tests.web.test_preguntar import _tarjeta

pytestmark = pytest.mark.db

A_MANO = "Esta copia no registra ninguna corrida de la tubería: sus datos se cargaron a mano."
SIN_PERMISO = "Esta copia no deja a la web leer sus corridas."
PAGINAS = ("/", "/cobertura")


def _hoy_de_la_base(conn):
    """El día de Madrid según la base, el reloj con el que la web juzga el atraso."""
    return conn.execute("SELECT (now() AT TIME ZONE 'Europe/Madrid')::date").fetchone()[0]


def _linea_de_frescura(html: str) -> str | None:
    """El texto del `<p class="frescura">` de una página, o `None` si no lo tiene."""
    encontrados = re.findall(r'<p class="frescura">(.*?)</p>', html, re.S)
    assert len(encontrados) <= 1
    return encontrados[0] if encontrados else None


@pytest.mark.parametrize("ruta", PAGINAS)
def test_sin_corridas_la_linea_dice_que_se_cargo_a_mano(demo, ruta):
    html = demo["cliente"].get(ruta).text
    assert _linea_de_frescura(html) == A_MANO
    # Mobiliario de la página: ninguna de las líneas `ln` es la suya.
    assert not any("corrida" in linea for linea in lineas_de(html))
    assert html.count('class="ln') == len(lineas_de(html))


@pytest.mark.parametrize("ruta", PAGINAS)
def test_con_una_corrida_la_linea_dice_cuando_y_hasta_que_dia(demo, ruta):
    hoy = _hoy_de_la_base(demo["admin"])
    _registrar(demo["admin"], _corrida(hoy=hoy))
    html = demo["cliente"].get(ruta).text
    linea = _linea_de_frescura(html)
    assert linea is not None
    assert "Última corrida de la tubería:" in linea and "Datos al día hasta el" in linea
    assert f"Datos al día hasta el {hoy - timedelta(days=1)}." in linea   # `hoy` menos un día
    assert "más atrasados" not in linea
    assert not any("corrida" in l for l in lineas_de(html))


@pytest.mark.parametrize("ruta", PAGINAS)
def test_con_los_datos_diez_dias_atrasados_la_linea_lo_dice(demo, ruta):
    hoy = _hoy_de_la_base(demo["admin"])
    _registrar(demo["admin"], _corrida(hoy=hoy - timedelta(days=10)))
    linea = _linea_de_frescura(demo["cliente"].get(ruta).text)
    assert linea is not None
    assert (f"Datos al día hasta el {hoy - timedelta(days=11)}, hace 11 días: "
            "más atrasados de lo que deja la corrida diaria.") in linea


def test_la_linea_va_en_su_sitio_en_cada_pagina(demo):
    inicio = demo["cliente"].get("/").text
    # En `/`, dentro del bloque de lo cargado y después de su párrafo.
    bloque = inicio.split('<div class="titulo-de-bloque">')[1].split("</div>")[0]
    assert bloque.index("<p>Los días y meses") < bloque.index('<p class="frescura">')
    cobertura = demo["cliente"].get("/cobertura").text
    assert cobertura.index('<p class="sub">') < cobertura.index('<p class="frescura">')


@pytest.mark.parametrize("ruta", ("/retrasos", "/metricas", "/buscar?q=cruz", "/ficha?q=cruz",
                                  "/preguntar"))
def test_las_demas_paginas_no_llevan_la_linea(demo, ruta):
    _registrar(demo["admin"], _corrida())
    html = demo["cliente"].get(ruta).text
    assert 'class="frescura"' not in html and "Última corrida" not in html


def test_una_cobertura_con_un_periodo_malo_no_lleva_la_linea(demo):
    respuesta = demo["cliente"].get("/cobertura", params={"desde": "2025-13"})
    assert respuesta.status_code == 400
    assert 'class="frescura"' not in respuesta.text


def test_la_pagina_lee_la_corrida_mas_nueva_en_cada_vista(demo):
    admin = demo["admin"]
    _registrar(admin, _corrida(resultado=corridas.INCOMPLETA))
    assert "incompleta" in demo["cliente"].get("/").text
    _registrar(admin, _corrida(resultado=corridas.FALLIDA))
    assert "fallida" in demo["cliente"].get("/").text


def test_sin_el_permiso_de_columnas_la_pagina_contesta_y_lo_dice(demo):
    admin = demo["admin"]
    admin.execute(
        f"REVOKE SELECT ({', '.join(corridas.COLUMNAS_DE_LA_WEB)}) ON public.corrida"
        f" FROM {esquema.ROL_PAGINAS}")
    admin.commit()
    for ruta in PAGINAS:
        respuesta = demo["cliente"].get(ruta)
        assert respuesta.status_code == 200
        assert _linea_de_frescura(respuesta.text) == SIN_PERMISO


def test_en_una_copia_sin_corrida_las_paginas_contestan_y_dicen_que_fue_a_mano(demo):
    admin = demo["admin"]
    admin.execute("DROP TABLE publicacion, corrida_fuente, corrida")
    admin.commit()
    aplicar_roles(admin)    # el fichero de roles corre sin la tabla
    for ruta in PAGINAS:
        respuesta = demo["cliente"].get(ruta)
        assert respuesta.status_code == 200
        assert _linea_de_frescura(respuesta.text) == A_MANO


def test_la_linea_es_la_de_frescura_con_lo_que_lee_la_base(demo):
    _registrar(demo["admin"], _corrida(hoy=_hoy_de_la_base(demo["admin"])))
    conn = conectar(demo["dsn_paginas"])
    try:
        esperada = frescura.linea(corridas.ultima_corrida(conn))
    finally:
        conn.close()
    assert _linea_de_frescura(demo["cliente"].get("/").text) == esperada


# --- La recarga, de extremo a extremo -----------------------------------------------------


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Falso:
    nombre = "falso"

    def traducir(self, mensajes, *, timeout):
        return Traduccion("SELECT 1 AS n", "cuenta", json.dumps({"sql": "SELECT 1 AS n"}), 10)


def _app_vigilada(demo, *, con_sello=True, periodo=("## periodo: viejo",)):
    """Una app con la recarga en el hilo de la petición (`iniciar` la corre en el acto) y un
    reloj que mueve el test; devuelve el cliente y el reloj."""
    admin = demo["admin"]
    sello = corridas.sello(admin) if con_sello else None
    admin.rollback()
    reloj = Reloj()
    config = Configuracion(
        dsn_paginas=demo["dsn_paginas"], dsn_chat=demo["dsn_chat"], traductor=Falso(),
        esquema_texto="E", ejemplos=(),
        cargado=recarga.Cargado(sello=sello, periodo=periodo, listas_cerradas=LISTAS))
    app = crear_app(config, reloj=reloj, iniciar=lambda tarea: tarea())
    return TestClient(app), reloj


def _lineas_del_periodo(cliente):
    html = cliente.get("/preguntar", params={"q": "¿n?"}).text
    return lineas_de(_tarjeta(html))


def _periodo_de_la_base(demo):
    conn = conectar(demo["dsn_paginas"])
    try:
        return list(web_app.leer_periodo_cargado(conn))
    finally:
        conn.close()


def test_una_recarga_a_mitad_de_pregunta_no_mezcla_dos_copias_en_la_tarjeta(demo):
    # Revisión de la tarea 3: la pregunta toma `copia.actual` una vez. Aquí la recarga
    # corre mientras el modelo traduce, y la tarjeta sigue con lo que la pregunta tomó.
    pendientes = []

    class TraduceYRecarga(Falso):
        def traducir(self, mensajes, *, timeout):
            while pendientes:
                pendientes.pop()()
            return super().traducir(mensajes, timeout=timeout)

    admin = demo["admin"]
    sello = corridas.sello(admin)
    admin.rollback()
    reloj = Reloj()
    config = Configuracion(
        dsn_paginas=demo["dsn_paginas"], dsn_chat=demo["dsn_chat"],
        traductor=TraduceYRecarga(), esquema_texto="E", ejemplos=(),
        cargado=recarga.Cargado(sello=sello, periodo=("## periodo: viejo",),
                                listas_cerradas=LISTAS))
    cliente = TestClient(crear_app(config, reloj=reloj, iniciar=pendientes.append))
    _registrar(admin, _corrida())
    reloj.t += recarga.INTERVALO + 1
    assert _lineas_del_periodo(cliente) == ["## periodo: viejo"]   # recargó a mitad
    assert not pendientes
    assert _lineas_del_periodo(cliente) == partido(_periodo_de_la_base(demo))


def test_una_recarga_que_falla_cierra_las_conexiones_que_abrio(demo, monkeypatch):
    # Revisión de la tarea 3: una fuga aquí sería una conexión por minuto mientras falle.
    abiertas = []
    conectar_real = web_app.conectar

    def contada(dsn):
        abiertas.append(conectar_real(dsn))
        return abiertas[-1]

    def cae(conn):
        raise RuntimeError("marca-secreta")

    cliente, reloj = _app_vigilada(demo)
    _registrar(demo["admin"], _corrida())
    monkeypatch.setattr(web_app, "conectar", contada)
    monkeypatch.setattr(web_app, "leer_periodo_cargado", cae)
    reloj.t += recarga.INTERVALO + 1
    cliente.get("/retrasos")
    assert len(abiertas) >= 3            # el sello, y las dos de la lectura que cayó
    assert all(conn.closed for conn in abiertas)


def test_una_corrida_nueva_recarga_el_periodo_tras_el_intervalo(demo):
    cliente, reloj = _app_vigilada(demo)
    assert _lineas_del_periodo(cliente) == ["## periodo: viejo"]
    _registrar(demo["admin"], _corrida())
    # Antes del minuto: la petición no comprueba nada y la tarjeta sigue con lo viejo.
    reloj.t += recarga.INTERVALO - 1
    assert _lineas_del_periodo(cliente) == ["## periodo: viejo"]
    # Pasado el minuto, una petición dispara la recarga; la siguiente ya ve lo nuevo.
    reloj.t += 2
    cliente.get("/retrasos")
    nuevo = _lineas_del_periodo(cliente)
    assert nuevo != ["## periodo: viejo"]
    assert nuevo == partido(_periodo_de_la_base(demo))


def test_las_listas_cerradas_tambien_se_recargan(demo, monkeypatch):
    vistas = []
    preguntar_real = flujo.preguntar

    def espia(texto, **kwargs):
        vistas.append(kwargs["listas_cerradas"])
        return preguntar_real(texto, **kwargs)

    monkeypatch.setattr(web_app.flujo, "preguntar", espia)
    cliente, reloj = _app_vigilada(demo)
    _lineas_del_periodo(cliente)
    assert vistas == [LISTAS]
    _registrar(demo["admin"], _corrida())
    reloj.t += recarga.INTERVALO + 1
    cliente.get("/retrasos")
    _lineas_del_periodo(cliente)
    conn = conectar(demo["dsn_chat"])
    try:
        de_la_base = esquema.listas_cerradas(conn)
    finally:
        conn.close()
    assert vistas[-1] == de_la_base and vistas[-1] != LISTAS


def test_sin_sello_la_app_no_vigila_la_copia(demo):
    cliente, reloj = _app_vigilada(demo, con_sello=False)
    _registrar(demo["admin"], _corrida())
    reloj.t += 10 * recarga.INTERVALO
    cliente.get("/retrasos")
    assert _lineas_del_periodo(cliente) == ["## periodo: viejo"]


def test_una_recarga_que_falla_deja_servir_lo_viejo_y_no_rompe_la_pagina(demo, monkeypatch):
    cliente, reloj = _app_vigilada(demo)
    _registrar(demo["admin"], _corrida())

    def cae(conn):
        raise RuntimeError("marca-secreta")

    monkeypatch.setattr(web_app, "leer_periodo_cargado", cae)
    reloj.t += recarga.INTERVALO + 1
    assert cliente.get("/retrasos").status_code == 200
    assert _lineas_del_periodo(cliente) == ["## periodo: viejo"]


# --- Los NIF de `organo`, con el sello con que se leyeron ---------------------------------


def _lecturas_de_organo(monkeypatch):
    lecturas = []
    leer_real = web_app.leer

    def contada(conn, **kwargs):
        lecturas.append(kwargs["tablas"])
        return leer_real(conn, **kwargs)

    monkeypatch.setattr(web_app, "leer", contada)
    return lambda: len([t for t in lecturas if t == ("organo",)])


def test_los_organos_se_leen_otra_vez_cuando_cambia_el_sello_y_no_antes(demo, monkeypatch):
    organos = _lecturas_de_organo(monkeypatch)
    cliente, reloj = _app_vigilada(demo)
    cliente.get("/buscar", params={"q": "prueba"})
    cliente.get("/buscar", params={"q": "cruz"})
    assert organos() == 1                       # dos páginas bajo un sello: una lectura
    _registrar(demo["admin"], _corrida())
    reloj.t += recarga.INTERVALO + 1
    cliente.get("/buscar", params={"q": "prueba"})    # dispara la recarga; esta ya la ve
    assert organos() == 2
    cliente.get("/buscar", params={"q": "cruz"})
    assert organos() == 2


def test_sin_sello_los_organos_se_leen_una_vez_como_siempre(demo, monkeypatch):
    organos = _lecturas_de_organo(monkeypatch)
    cliente, reloj = _app_vigilada(demo, con_sello=False)
    cliente.get("/buscar", params={"q": "prueba"})
    _registrar(demo["admin"], _corrida())
    reloj.t += 10 * recarga.INTERVALO
    cliente.get("/buscar", params={"q": "cruz"})
    assert organos() == 1


def test_las_conexiones_de_la_recarga_no_esperan_sin_limite(demo, monkeypatch):
    # Revisión del líder, N-2: una conexión muda dejaría la recarga parada horas.
    from psycopg.conninfo import conninfo_to_dict

    pedidas = []
    conectar_real = web_app.conectar

    def anotada(dsn):
        pedidas.append(conninfo_to_dict(dsn))
        return conectar_real(dsn)

    cliente, reloj = _app_vigilada(demo)
    _registrar(demo["admin"], _corrida())
    monkeypatch.setattr(web_app, "conectar", anotada)
    reloj.t += recarga.INTERVALO + 1
    cliente.get("/retrasos")
    de_la_recarga = [d for d in pedidas if "keepalives_idle" in d]
    assert len(de_la_recarga) == 3                  # el sello, y las páginas y el chat al leer
    for dsn in de_la_recarga:
        assert {k: str(v) for k, v in web_app.CONEXION_DE_LA_RECARGA.items()}.items() <= dsn.items()
    assert _lineas_del_periodo(cliente) != ["## periodo: viejo"]   # y la recarga funcionó
