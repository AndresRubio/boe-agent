-- 0024_buscar_adjudicatarios.sql -- el adjudicatario del BOE se busca por su
-- nombre: una función, `buscar_adjudicatarios(text)`, sobre el índice que
-- `0018` ya construyó y ninguna función usaba. Ni índice, ni tabla, ni una
-- fila escrita.
--
-- Diseño: `docs/superpowers/specs/2026-09-24-unidad-p3b-adjudicatarios-design.md`
-- (§1 medido, §2.1 la función, §5 criterios P3b-C1..C14).
--
-- ## (a) Lo que `0018` dejó dicho, y ya no es verdad
--
-- La cabecera de `0018`, §(f), dice que `contrato.adjudicatario_raw` "tiene
-- índice y ninguna función en v1". `0018` está aplicada y congelada en 5433
-- y su checksum cubre el fichero entero, comentarios incluidos: no se puede
-- corregir allí. Se corrige aquí: desde `0024` la función existe, y es ésta.
--
-- ## (b) La expresión es la del índice, carácter por carácter
--
-- `contrato_busqueda_idx` indexa `to_tsvector('spanish',
-- normalizar_busqueda(adjudicatario_raw))` sobre `valid_to IS NULL`. El
-- planificador sólo lo usa si la consulta repite esa expresión; una que
-- difiera en una llamada sigue devolviendo lo mismo, recorriendo la tabla
-- entera, y sólo un `EXPLAIN` lo diría
-- (`tests/db/test_adjudicatarios_texto.py` lo ata al texto de `0018`).
--
-- ## (c) Dos clases de fila
--
-- El adjudicatario no tiene dimensión: su única identidad es la cadena del
-- NIF, y la ficha (F1) cruza contratos por `upper(nif_adjudicatario)`
-- porque el parser del BOE no pasa el NIF a mayúsculas.
--
-- - **NIF completo** (no nulo y sin `*`): una fila por
--   `upper(nif_adjudicatario)`, con `clave = 'nif:' || upper(...)`, la
--   cuenta de grafías que casan, la de filas vigentes que casan, y como
--   `nombre` la grafía QUE CASA más frecuente (empate: la menor con
--   `COLLATE "C"`). El nombre es de presentación: no se guarda.
-- - **NIF enmascarado o ausente**: UNA FILA POR CONTRATO, sin agregar
--   nunca. Agruparlas por nombre y máscara juntaría contratos de anuncios
--   distintos bajo una persona física supuesta y los contaría: un perfil
--   por persona, que F1 (DF1-5) y la regla "never re-identify" de
--   `AGENTS.md` rechazan. Una máscara no se compara, no se cruza y no se
--   funde con ningún NIF completo ni con `entidad`. Llevan `clave` NULL,
--   `con_ficha` falso, y su `documento_id` y `lote` para que cada fila diga
--   de qué anuncio sale.
--
-- ## (d) Ni dinero ni ranking
--
-- No devuelve ningún importe: la búsqueda lleva a la ficha, no suma nada.
-- El orden es determinista y sin ranking (`0018` §(h)); una consulta vacía
-- o hecha de palabras vacías devuelve cero filas (`0018` §(g)).

CREATE FUNCTION buscar_adjudicatarios(texto text)
RETURNS TABLE (
  clave                text,
  nif                  text,
  nombre               text,
  grafias_coincidentes bigint,
  adjudicaciones       bigint,
  con_ficha            boolean,
  documento_id         text,
  lote                 text
)
LANGUAGE sql STABLE
AS $$
  WITH coincidentes AS (
    SELECT c.documento_id, c.lote, c.adjudicatario_raw, c.nif_adjudicatario,
           (c.nif_adjudicatario IS NOT NULL
            AND position('*' IN c.nif_adjudicatario) = 0) AS completo
    FROM contrato c
    WHERE c.valid_to IS NULL
      AND to_tsvector('spanish', normalizar_busqueda(c.adjudicatario_raw))
          @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  ),
  por_grafia AS (
    SELECT upper(nif_adjudicatario) AS nif_mayusculas, adjudicatario_raw, count(*) AS veces
    FROM coincidentes
    WHERE completo
    GROUP BY 1, 2
  ),
  por_nif AS (
    SELECT nif_mayusculas,
           count(*) AS grafias,
           sum(veces)::bigint AS filas,
           (array_agg(adjudicatario_raw
                      ORDER BY veces DESC, adjudicatario_raw COLLATE "C"))[1] AS preferida
    FROM por_grafia
    GROUP BY nif_mayusculas
  )
  SELECT r.*
  FROM (
    SELECT 'nif:' || nif_mayusculas, nif_mayusculas, preferida, grafias, filas,
           true, NULL::text, NULL::text
    FROM por_nif
    UNION ALL
    SELECT NULL::text, nif_adjudicatario, adjudicatario_raw, 1::bigint, 1::bigint,
           false, documento_id, lote
    FROM coincidentes
    WHERE NOT completo
  ) AS r (clave, nif, nombre, grafias_coincidentes, adjudicaciones, con_ficha,
          documento_id, lote)
  ORDER BY r.adjudicaciones DESC, r.con_ficha DESC, r.clave, r.nombre COLLATE "C",
           r.nif, r.documento_id, r.lote
$$;
