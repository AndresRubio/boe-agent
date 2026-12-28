"""Las migraciones congeladas, fijadas por su huella sin base de datos.

**Por qué existe.** `aplicar` compara cada migración ya aplicada con su fichero
y lanza `MigracionAlterada` si cambió (`boe_agent/db/migraciones.py`). Pero eso
sólo salta contra una base que ya aplicó el fichero -- la de desarrollo, en el
5433 --: un contenedor de test recién creado no tiene nada aplicado, así que
aplica el fichero editado en silencio, y todos los tests `db` corren sobre uno
así. Hasta este fichero, editar una migración congelada dejaba la tanda entera
en verde, y el primer aviso habría sido el comando siguiente contra el 5433.
Aquí la huella se comprueba sin base: el mismo rojo, antes, en cualquier
máquina.

**De dónde salen las huellas.** Son `migraciones._checksum` de cada fichero, la
misma función que usa `aplicar`, para que esto y `MigracionAlterada` no puedan
discrepar sobre qué es "cambiar". Iguales, fichero a fichero, a la tabla
`migracion` del 5433: 31 filas, `0001`--`0031`, leídas el 2026-10-13; 33 filas,
`0001`--`0033`, desde que Claude aplicó `0032` (O-1) y `0033` (A8) el 2026-10-16, a la
palabra del dueño, con `migraciones.aplicar` (PROGRESS §55).
37 filas, `0001`--`0037`, desde que el dueño aplicó `0034` a `0037` el 2026-10-19
(O-7) con `proyeccion_boe`; las cuatro huellas, iguales a las de la tabla.
38 filas, `0001`--`0038`, desde que Claude aplicó `0038` (A6, O-8) el 2026-10-19, a la
palabra del dueño, con `migraciones.aplicar` (PROGRESS §68); su huella, igual a la de la
tabla en el 5433 y en la copia de la demo (5434).
39 filas, `0001`--`0039`, desde que Claude aplicó `0039` (A2b y A3b, O-9) el 2026-10-20,
a la palabra del dueño, con `migraciones.aplicar` (PROGRESS §71); su huella, igual a la de
la tabla en el 5433 y en la copia de la demo (5434).
40 filas, `0001`--`0040`, desde que Claude aplicó `0040` (CH-2) el 2026-10-26, a la palabra
del dueño, con `migraciones.aplicar` (PROGRESS §79); su huella, igual a la de la tabla en el
5433 y en la copia de la demo (5434).
41 filas, `0001`--`0041`, desde que Claude aplicó `0041` (O-10) el 2026-10-28, a la palabra
del dueño, con `migraciones.aplicar` (PROGRESS §83); su huella, igual a la de la tabla en el
5433 y en la copia de la demo (5434).
44 filas, `0001`--`0044`, desde que Claude aplicó `0042`, `0043` y `0044` (T2a y B6, O-18) el
2026-11-14, a la palabra del dueño, con `migraciones.aplicar` desde `main` en `7474829`; sus tres
huellas, iguales a las de la tabla en el 5433.
La copia de la demo (5434) aún no las tiene: las recibe con el volcado de la tubería.
46 filas, `0001`--`0046`, desde que Claude aplicó `0045` y `0046` (ALM-1 a ALM-3, O-20) el
2026-11-18, a la palabra del dueño, con `migraciones.aplicar` desde `main` en `b542d46`, tras
una copia completa; sus dos huellas, iguales a las de la tabla en el 5433. La copia de la demo
(5434) tampoco las tiene aún.
47 filas, `0001`--`0047`, desde que Claude aplicó `0047` (O-29) el 2026-12-27, a la palabra del
dueño, con `escritura.abrir` desde `main` en `98894ed`, tras una copia completa; su huella, igual
a la de la tabla en el 5433. La copia de la demo (5434) aún no la tiene.
48 filas, `0001`--`0048`, desde que Claude aplicó `0048` (O-30) el 2026-12-28, a la palabra del
dueño, con `escritura.abrir` desde `main` en `1b9adf8`, tras una copia completa; su huella, igual
a la de la tabla en el 5433. La copia de la demo (5434) recibió `0047` y `0048` con el volcado de ese día.

**La política** (`pruebas.md`, «Frozen migrations are pinned, and rules go on the live definition»):

- cuando una migración se aplica al 5433, su línea entra en `CONGELADAS` en el
  mismo cambio que borra sus ataduras de texto;
- las ataduras de texto sobre el SQL de una migración viven sólo mientras no
  está congelada: después, una edición la detecta esto, y lo único que esas
  ataduras podrían ver es una edición prohibida;
- las reglas sobre el esquema VIGENTE se escriben sobre la última definición
  de cada objeto (`tests/db/test_definiciones_vigentes.py`), nunca sobre un
  fichero numerado, para que la migración que lo redefina pase por ellas;
- una congelada no se corrige editándola, ni siquiera un comentario: se añade
  una migración numerada nueva.
- una línea de `CONGELADAS` no cambia nunca una vez escrita: editar a la vez una
  congelada y su huella pasa este test, y es justo lo que prohíbe. Lo para la
  revisión, no el test (revisión adversaria de la ronda 2 de la poda,
  2026-10-14).

Sin base de datos: no lleva `db`.
"""

from boe_agent.db.migraciones import DIRECTORIO_POR_DEFECTO, _checksum

#: Nombre de fichero -> sha256 del fichero entero, comentarios incluidos.
CONGELADAS = {
    "0001_migracion.sql": "0194e5c6c8e52beeef282f9462f4de3422aed61d9092944ef9c130010185e9b3",
    "0002_taxonomias.sql": "32f4608e5d758010a267ae78b2bee1522faea9615cf454334f318ce89c9794fa",
    "0003_coherencia_temporal.sql": "6c0866ca1f9c0102f6a0754398d28cae8f6f1638e644a29f536c2c723594344b",
    "0004_l0_paginas.sql": "a64748f84996342744490ee1f4db1a7e341eb178505a66cccfb40564aa7c795d",
    "0005_l0_page_size.sql": "0ca294fb8d0dd09070a717079d2f3f4d843c1c01a6328ee52aac048825d6706f",
    "0006_conteos_dia.sql": "9b1183bf8baa95436d2aa4882a73dff048cfe20f7f718ef79a7be3bb260c91a0",
    "0007_l1_concesiones.sql": "bbcb348c4a73cad5fffde61a8268a0d62b6c4db09e92fe1a360caaf17d6493d0",
    "0008_entidades.sql": "71a0ba47a8dc103d421853f3b480ad48a3f82d79613bfeb5f44f9592685def32",
    "0009_l0_documentos.sql": "cdf368faa15eae089c0479454b01090c06ecd0d450735625909f91c8e8d2541e",
    "0010_l1_contratos.sql": "25b68f396524b5856c778963a402aaff4d23e9f3c35f9379b410b62b147be6d5",
    "0011_observaciones_boe.sql": "5d1033371f058d02516efcbf770a9ea18e97b0fd14d094ee4f399ec9e34b4677",
    "0012_convocantes.sql": "3c6db3cb61d888ba8a9364d6be8ed448a98b89018a882899adfca9b27b204ada",
    "0013_organos.sql": "ce7670c539aa1f68d3f898afe8f47093637b0eb604b2ae2722c74c5a7a70597b",
    "0014_vistas.sql": "b7a6fc953323e78c231d074ab1df9f60ab89f506a725417c97036c0a798039dc",
    "0015_l0_paginas_ventana_iso.sql": "b57ed244a58e154841618bb145674aa1bf780d7e0ac64d4740d6a0207d15f303",
    "0016_tipo_entidad.sql": "919e8b846f0d8d6c1b09d1e832dba9b4d8b65adcc27c09e11434bab91d18dcfd",
    "0017_retraso_publicacion.sql": "34096ece91885f6e1125fa440a21bfd9079cce0f767ca2de9633fe649682e2fe",
    "0018_busqueda.sql": "3e5a3dc7a3efaf7e0c1ffe657c3f54ec8aafde5cf2365bd32eb6d1ff9fe65a4b",
    "0019_metricas.sql": "0830d2d92971a04100992d02ab3a531972b871c92ac64f869e3f2146f62f910c",
    "0020_companera_comprador.sql": "6ea30783b34958bcc086023ba07267a26bece5ad21a5379d217dbabc88a5daf9",
    "0021_cola_de_trabajo.sql": "1ba35a2718637e424aadf24b82879aff49ff60ad80af4ccbc4d888c4d4d52b87",
    "0022_retiradas.sql": "6b4f5c2f980e9de62cc132ed73c6a0791e5cb807308216d4eb90625502deab7e",
    "0023_descartes_vigentes.sql": "82dcbd535ad1267559ee86e0fcbf0937cd4274f95d6dedb320575a3ef79f7d86",
    "0024_buscar_adjudicatarios.sql": "c6a97fe845136469d3ea519515983bfee5f3eb6c7f4fe89ea13efc74c6a2a8da",
    "0025_metricas_nif_adjudicatario.sql": "3cbb962740310b9a855940ec523f1f79575cb2702259aa32be27bdaeec1ba62c",
    "0026_procedimiento.sql": "d7e7ed5108c0ea1faa6ed99585c988425e6868538b8967040b4172ad66c7dc37",
    "0027_ruta_convocatoria.sql": "ac9a4dcb70fd740c61892051b3be5842c22696d9bf5e0468d82240d5c1e5e23e",
    "0028_importe_cero.sql": "8055167e1a4d215669591e8f9debd990b68c80112338effb3034a41768674195",
    "0029_varios_adjudicatarios.sql": "6952db0dfd56cc31bb0ca311c4530f7bf04bc849268bf22cb964a5bb373880f6",
    "0030_cuarentena_parcial.sql": "24fa09734cbb51ea71b19a4cbb59f5adc553b47f728459cf3a9de58f69814e59",
    "0031_desempate_dinero_retirado.sql": "c77022f3b1fee3a5f0c2df431860ef3bec9f74e6d0a748532fdf93f3e00ca740",
    "0032_cuarentena_por_registro_y_reflejo.sql": "b694afbdd47f1556ce8dcb07ea2355df3f56df3f2d7b1639165c32b76a9530db",
    "0033_periodo.sql": "680b028d2f7d85794b02f0b8cc3a44b4be0e61ee0d264a900d3593849e6db4a3",
    "0034_cpv_pyme.sql": "499e2477c0c43905e156e71c96fd6888bd63a9dcc296ef8ab3a609e55a6edbf0",
    "0035_metricas_contratos.sql": "9d7be276da5aab77fe625fd1f57369a09a324a02ed8b9a33a580f3011a959b21",
    "0036_cobertura_periodo.sql": "82f83b625ae0a70bce2e4f562f49a83becb46b20b297ff1b542fcfaaab95337f",
    "0037_periodo_rapido.sql": "3302be0f890b060be1db14f382437d76e77968ad5cd5b575a79a4eea157fcd55",
    "0038_retraso_convocante.sql": "1826148161d60a3d2b5508b1b790a6c80632a88bb6e881fca6d462c6cff15c59",
    "0039_cpv_pyme_paginas.sql": "da627af1ed10fd3c067e7e1bd9a14693e134def757932dac7ad2e6df33566ed7",
    "0040_cobertura_barata.sql": "fb74a6fc301fff9eecc6707b251208b10c7ebee412afbe8537460ef02ab7629b",
    "0041_metricas_paralelas.sql": "54c3cb393b9b2d05ac983972cfde89eb3bdbb15c24a798315dcf4223ebb67ab8",
    "0042_corridas.sql": "6f58268350e98ed179354956e11933e6a538ecca95c3e2f23fd98ed30ba39ad0",
    "0043_recorte_de_l0.sql": "bd7f163e3d29bf2e4b47053d715df65702bc99eb9f865b6648f69559fa721d7e",
    "0044_merma_anclada.sql": "8e9c87877df50da7fe7b82b4ef6468b6ac1f707e653aa71cc73cec294efecf4c",
    "0045_ventanas_que_cuadran.sql": "70db965beadc8c63218fb1507da72fd6f5b916a63d5a6b351329590382c95d19",
    "0046_metricas_por_receptor.sql": "91cd332d9b86e3f3813fb39083ad06325fa061c69eb906ed5bfbc271cfaa994c",
    "0047_marcas_de_grafia.sql": "2bbbc09627fb0dbaf6ef9aae405cad67f605de2d4ed63be87ad774ef8c946ced",
    "0048_cifras_guardadas.sql": "50a92929ec6c6efb4761a63b6718fa6a9d3ac3bf8d91977d57595d798386ee2a",
}


def _en_disco() -> list[str]:
    """Los `.sql` de `migraciones/`, en el orden en que `aplicar` los aplica."""
    return sorted(f.name for f in DIRECTORIO_POR_DEFECTO.glob("*.sql"))


def test_cada_congelada_existe_y_conserva_su_huella():
    infractores = []
    for nombre, huella in CONGELADAS.items():
        fichero = DIRECTORIO_POR_DEFECTO / nombre
        if not fichero.is_file():
            infractores.append(f"{nombre}: ya no está en migraciones/")
        elif _checksum(fichero) != huella:
            infractores.append(f"{nombre}: su sha256 ya no es {huella[:12]}…")
    assert not infractores, (
        "migraciones congeladas que han cambiado:\n  "
        + "\n  ".join(infractores)
        + "\nestán aplicadas en la base del 5433, y allí `aplicar` lanzaría "
        "`MigracionAlterada`. Deshaz el cambio y añade una migración numerada "
        "nueva en su lugar"
    )


def test_las_congeladas_son_el_principio_de_migraciones():
    """Un fichero nuevo que se ordene DELANTE de una congelada lo aplicaría el
    5433 el último y una base nueva en su sitio: los dos esquemas divergirían
    sin que nada fallase. Lo mismo cubre una congelada renombrada."""
    en_disco = _en_disco()
    congeladas = list(CONGELADAS)
    ultima = congeladas[-1]
    colados = [n for n in en_disco if n not in CONGELADAS and n < ultima]
    perdidas = [n for n in congeladas if n not in en_disco]
    infractores = [
        f"{n}: no está congelado y se ordena delante de "
        f"{next(c for c in congeladas if c > n)}"
        for n in colados
    ] + [f"{n}: congelada que ya no está con ese nombre" for n in perdidas]
    assert not infractores and en_disco[: len(congeladas)] == congeladas, (
        "las migraciones congeladas ya no son el principio de migraciones/:\n  "
        + "\n  ".join(infractores or ["el orden de migraciones/ no es el de CONGELADAS"])
        + "\nuna migración nueva lleva un número mayor que la última congelada"
    )


def test_la_cronica_del_modulo_nombra_la_ultima_congelada_y_su_cuenta():
    """La confesión del 2026-10-28: al congelar `0041` una edición pisó la
    línea de `0040` de la crónica del docstring y sólo la salvó releerla.
    Que la crónica nombre la cuenta y el tramo vigentes los ata a
    `CONGELADAS`; una línea histórica pisada ya no cuadraría con la que su
    congelación añadió."""
    cronica = __doc__ or ""
    ultima = sorted(CONGELADAS)[-1][:4]
    assert f"{len(CONGELADAS)} filas, `0001`--`{ultima}`" in cronica
    for numero in ("0038", "0039", "0040", "0041", "0044"):
        assert f"`0001`--`{numero}`" in cronica, f"la línea histórica de {numero} ya no está"
