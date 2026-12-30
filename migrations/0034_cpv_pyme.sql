-- 0034_cpv_pyme.sql -- el CPV que publica `<materias_cpv>` (A2) y la marca
-- `es_pyme` del adjudicatario (A3) en `contrato`.
--
-- Diseño (2026-10-16; `es_pyme` sólo `true` o `NULL`, decisión del dueño):
-- `docs/superpowers/specs/2026-10-16-unidad-a2-a3-cpv-pyme-design.md`.
--
-- ## (a) De dónde salen, medido
--
-- 5433, sólo lectura, 2026-10-16 (`0001`–`0033`), sobre las 1.238
-- formalizaciones con fila vigente en `contrato` (1.648 filas); diseño §2:
--
--   CPV: `<analisis>/<materias_cpv>`, hermano de `<procedimiento>` y `<tipo>`
--     (`0026`), presente y no vacío en 1.238 de 1.238. Una línea por código,
--     `NNNNNNNN etiqueta`, y TODA línea de todo anuncio se lee así. Líneas
--     por formalización: 1 en 1.086, 2 en 116, 3 en 21, 4 en 9, 5 en 4, 7 en
--     2. Los códigos son gruesos (división, alguno de grupo); los de ocho
--     cifras finas están en el texto libre de 1.122 (90,6%) y no se guardan
--     aquí (A2b en `pendientes.md`).
--   `es_pyme`: nunca un campo con etiqueta. Un par sin etiqueta dentro del
--     grupo del adjudicatario, «El adjudicatario es una PYME.», en 882 de las
--     1.648 filas; 766 no lo traen. Las dos plantillas lo imprimen (raíz 12 y
--     raíz 5). Ninguna frase negativa en ningún anuncio de L0.
--
-- ## (b) Por qué no son datos de la puja (decisión 16)
--
-- La decisión 16 ya dice que `es_pyme` sobrevive porque describe al GANADOR,
-- no a los licitadores; el CPV describe lo que se compró. Ninguno dice nada
-- de las ofertas. Los dos conjuntos cerrados de la decisión 16
-- (`Contrato._fields` y las columnas de `contrato`) crecen en exactamente
-- estos tres nombres, con nota fechada en `specs/storage/00-decisions.md`.
-- `Número de ofertas recibidas de PYMEs` sigue fuera: eso sí es de la puja.
--
-- ## (c) Las columnas y sus CHECK
--
-- `cpv_raw` es el texto del elemento tal cual (el `*_raw` de la casa) y
-- `cpv_codigos` el código de cada línea, en el orden publicado y con los
-- repetidos. Si alguna línea no vacía no se lee, `cpv_codigos` es `NULL` y
-- `cpv_raw` se queda: una lista a medias no pasa nunca por la entera.
-- `cpv_raw`: la regla I1 de `0007` en la forma de `0013`, `NULL` o no vacío.
-- `cpv_codigos`: `NULL` o con algún código; una lista vacía no dice nada.
-- **Ninguna CHECK sobre qué códigos existen ni sobre su forma**, como `0026`
-- (c): dos meses de anuncios no enseñan el vocabulario, y este fichero se
-- congela al aplicarse.
--
-- `es_pyme` es `true` o `NULL`, NUNCA `false` (decisión del dueño,
-- 2026-10-16). `true`: el grupo del adjudicatario imprime la frase. `NULL`:
-- no la imprime, que quiere decir «el anuncio no lo dice». La fuente no
-- publica un no, así que leer la ausencia como `false` afirmaría lo que no se
-- publicó; una vista puede leer `NULL` como "no" más adelante, y lo contrario
-- no se podría deshacer. `CHECK (es_pyme)` lo dice: una CHECK sólo rechaza
-- `false`, y `NULL` pasa.
--
-- ## (d) El grano
--
-- El CPV es del anuncio y se repite en cada fila de lote y adjudicatario,
-- como el procedimiento (`0026` (d)). Quien agregue por código cuenta
-- `anuncios` y `lotes`, nunca "contratos", y nunca suma dinero entre los
-- códigos de un mismo anuncio: un anuncio con dos códigos contaría dos veces.
-- `es_pyme` sí es de la fila: del adjudicatario.
--
-- ## (e) Ninguna vista cambia
--
-- `v_adjudicacion` no se toca. El texto del esquema que lee el chat sale del
-- catálogo, así que una columna más en `v_adjudicacion` cambiaría la huella
-- del prompt (`3ef39f777eb8`), y `despliegue/roles_demo.sql` rechaza una
-- columna de array en una relación del chat. Servirlas (en `v_adjudicacion`,
-- en `ficha`, una métrica por CPV, una cuota de PYMEs) va con el re-horneado
-- de C8, que es del dueño: A2b y A3b en `pendientes.md`. Como nada las sirve
-- todavía, `v_cobertura` no gana compañeras; las añade quien las sirva.
-- `tests/db/test_contratos_esquema.py::TestElChatNoVeLoQueAnade0034` ata que
-- el texto del chat es el mismo antes y después de este fichero.
--
-- ## (f) Lo que cuesta
--
-- `PARSER_VERSION` pasa a `anuncios_l1/7` y `fila_hash` cubre las tres
-- columnas, así que la próxima `proyeccion_boe` vuelve a versionar TODA fila
-- vigente (1.648 en 5433) como `reparseados`: los bytes de L0 no han
-- cambiado. Las filas escritas antes de `/7` se quedan con las tres a `NULL`
-- hasta que se re-proyecte su día, y hasta entonces esos `NULL` no dicen nada
-- de la fuente. Aplicar este fichero en 5433 y re-proyectar
-- 2025-01-01..2025-02-28 es decisión del dueño (O-7).

ALTER TABLE contrato
  ADD COLUMN cpv_codigos text[],   -- el código de cada línea de `<materias_cpv>`, en orden
  ADD COLUMN cpv_raw     text,     -- `<analisis>/<materias_cpv>`, tal cual se publicó
  ADD COLUMN es_pyme     boolean;  -- `true` o `NULL`: «El adjudicatario es una PYME.»

ALTER TABLE contrato
  ADD CONSTRAINT contrato_cpv_raw_no_vacio
    CHECK (cpv_raw IS NULL OR cpv_raw <> ''),
  ADD CONSTRAINT contrato_cpv_codigos_no_vacio
    CHECK (cpv_codigos IS NULL OR cardinality(cpv_codigos) > 0),
  ADD CONSTRAINT contrato_es_pyme_solo_si
    CHECK (es_pyme);
