-- 0018_busqueda.sql -- búsqueda de texto completo (unidad P3): un solo
-- normalizador `normalizar_busqueda`, seis índices GIN de expresión y cuatro
-- funciones `buscar_*`. Ni una columna nueva, ni una fila escrita.
--
-- Diseño: `docs/superpowers/specs/2026-09-23-unidad-p3-busqueda-design.md`
-- (§2.1-§2.3, decisiones DP3-1..DP3-3); spec `postproceso/02-busqueda.md`;
-- decisión 19 (`postproceso/00-decisions.md`): sin capa vectorial en v1.
--
-- ## (a) Por qué un solo normalizador, y aplicado a los dos lados
--
-- Cruz Roja (`Q2866001G`) existe bajo 133 grafías en cuatro lenguas y seis
-- familias de mojibake (`tests/fixtures/concesiones_nif_Q2866001G.json`,
-- 1.925 registros verbatim). La configuración `spanish` lematiza bien
-- (`ESPAÑOLA` -> `español`, `VERMELLA` -> `vermell`), pero una `Ñ` corrupta
-- parte la palabra: `to_tsvector('spanish', 'ESPA¿OLA')` da `'espa' 'ola'`,
-- dos lexemas que ninguna consulta bien escrita pide. El normalizador existe
-- para cerrar ese hueco y nada más.
--
-- Se aplica a la expresión de cada índice Y a la consulta de cada
-- función, y es la MISMA función en los dos sitios: dos copias de la
-- normalización divergirían el día que se tocase una, y entonces un índice
-- deja de servir (su expresión ya no casa con la de la consulta) o una
-- consulta deja de encontrar lo que la fuente publicó corrompido, las dos
-- cosas en silencio. `tests/db/test_busqueda_texto.py` cuenta las llamadas.
--
-- ## (b) Qué hace, en este orden
--
-- 1. Las seis familias: las cinco medidas (`ingestion/08-measurements.md`, diseño
--    §1.1), **las de dos caracteres primero**: `Ã‘`, `Ã¿`, `Ã?` -> `Ñ`;
--    `Ã‰` -> `É`; después el suelto `Ð` -> `Ñ`; y por último `¿` -> `Ñ`,
--    **sólo entre dos letras** (`regexp_replace`, con `À-ÿ` explícito para
--    no depender de `lc_ctype`): `ESPA¿OLA` es mojibake, `¿cruz roja?` es
--    una pregunta, y convertir ese `¿` inicial daría `ÑCRUZ`, que no casa
--    con nada. El orden no es estético: `Ã¿` CONTIENE `¿`, y reemplazar
--    primero el corto dejaría `ESPAÃÑOLA`, otra palabra rota.
-- 2. `upper()`. La fuente publica casi todo en mayúsculas; quien busca, no.
-- 3. `translate('ÁÉÍÓÚÜáéíóúüñ' -> 'AEIOUUAEIOUUÑ')`: `Coruña`/`CORUÑA` y
--    `POLÍTICA`/`POLITICA` se encuentran. Las minúsculas van en la lista
--    porque `upper()` sólo las sube si `lc_ctype` conoce la letra: en un
--    servidor con `C`, `española` se quedaría en `ESPAñOLA` y no casaría con
--    la `Ñ` que escribe el paso 1. **`Ñ` se conserva**: es una letra, no una
--    tilde, y quitarla fundiría `AÑO` con `ANO`.
--
-- Es una heurística de BÚSQUEDA, no una corrección: un `¿` literal entre
-- letras en una descripción se indexa como `Ñ`. No cuesta nada -- el índice
-- no se sirve, sólo se consulta -- y se dice aquí para que nadie lo lea como
-- un arreglo del dato.
--
-- ## (c) Por qué `IMMUTABLE`, y por qué no `unaccent`
--
-- Un índice de expresión sólo admite funciones `IMMUTABLE`. `replace`,
-- `upper` y `translate` lo son; `unaccent()` es `STABLE` (depende de un
-- diccionario que se puede cambiar) y además exige `CREATE EXTENSION`,
-- que pide privilegios que este proyecto no debe suponer. `unaccent`,
-- `pg_trgm` y `fuzzystrmatch` están disponibles en el servidor de
-- desarrollo y sin instalar (medido el 2026-09-23); no hacen falta.
-- `STRICT`: un `NULL` (un `organo_raw` sin publicar) sale `NULL`, y
-- `to_tsvector` de `NULL` no casa con nada, que es lo correcto.
--
-- ## (d) Lo crudo no se toca
--
-- Ni un `UPDATE` ni un `DELETE` en este fichero: `nombre_raw`,
-- `convocatoria`, `organo_raw`... son la prueba de lo que la fuente
-- publicó (`02-busqueda.md`), y `0008` ya explica por qué normalizarlos en
-- sitio borraría la evidencia que esas columnas existen para conservar. La
-- forma normalizada vive SÓLO dentro de los índices y de las consultas.
--
-- ## (e) Por qué índices de expresión y no columnas `tsvector`
--
-- `concesion` es versionada y guardará ~19,7 M filas por año barrido; una
-- columna almacenada se escribiría también en cada versión con lápida, y
-- `COLUMNAS_VERSION` (`db/concesiones_versionadas.py`) ganaría una columna
-- que nadie lee. Un índice de expresión no ocupa sitio en la fila y no
-- cambia ningún `INSERT`. En las dos tablas versionadas (`concesion`,
-- `contrato`) el índice es **parcial** (`WHERE valid_to IS NULL`): la única
-- población que una búsqueda sirve es la vigente, y las funciones repiten
-- el predicado para que el planificador pueda usarlo.
--
-- Todos son no únicos, así que no restringen ninguna escritura: donde un
-- test clasifica los índices de una tabla, éstos van como "no restringen"
-- (`INDICES_QUE_NO_RESTRINGEN` en `db/concesiones_versionadas.py`).
--
-- ## (f) Qué aporta BOE, y por qué no hay `lote` ni `anuncio`
--
-- `02-busqueda.md` enumera `lote.descripcion` y `anuncio.organo_raw`.
-- **Ninguna de las dos tablas existe**: la decisión 16 las fundió en
-- `contrato` (`storage/00-decisions.md`, "Decision 16, reaffirmed"), que no
-- lleva columna de descripción. Lo que BOE aporta al corpus es el nombre
-- del comprador (`organo_grafia.organo_raw`) y el del adjudicatario
-- (`contrato.adjudicatario_raw`). Este último tiene índice y ninguna función
-- en v1 (diseño §2.3: cuatro funciones); queda preparado para quien la pida.
--
-- ## (g) Una consulta vacía es vacía, no todo
--
-- Las cuatro funciones parten de `plainto_tsquery('spanish',
-- normalizar_busqueda($1))`. Una consulta vacía o hecha sólo de palabras
-- vacías (`''`, `'de la'`) da un `tsquery` vacío: PostgreSQL avisa con un
-- `NOTICE`, `@@` sale falso para toda fila, y la función devuelve cero
-- filas -- nunca un error y nunca la tabla entera.
--
-- ## (h) El orden de las filas
--
-- Sin ranking en v1 (DP3-5): la búsqueda es la entrada a los filtros
-- estructurados, no un buscador. `buscar_entidades` ordena por
-- `veces_coincidentes DESC, clave` (diseño §2.3); las otras tres, por su
-- recuento descendente y su clave, sólo para que dos llamadas iguales
-- devuelvan lo mismo en el mismo orden.

-- `&XD1` es la sexta familia: `ESPA&XD1OLA` (una entidad HTML `&#XD1;`
-- mutilada) aparece 14 veces en la fixtura de 1.925 registros. Los specs la
-- daban por "no encontrada" en la re-medición de 5.867 registros del
-- 2026-09-13; la fixtura, capturada ese mismo día, la contiene. Va la
-- primera porque es la más larga y no comparte prefijo con las otras.
CREATE FUNCTION normalizar_busqueda(texto text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
AS $$
  SELECT translate(
           upper(
             regexp_replace(
               replace(replace(replace(replace(replace(replace(
                 $1,
                 '&XD1', 'Ñ'),
                 'Ã‘', 'Ñ'),
                 'Ã¿', 'Ñ'),
                 'Ã?', 'Ñ'),
                 'Ã‰', 'É'),
                 'Ð', 'Ñ'),
               '([A-Za-zÀ-ÿ])¿(?=[A-Za-zÀ-ÿ])', '\1Ñ', 'g')
           ),
           'ÁÉÍÓÚÜáéíóúüñ', 'AEIOUUAEIOUUÑ')
$$;

-- Los seis índices del diseño §2.2. Cada expresión es, carácter por
-- carácter, la que usa su función más abajo: si divergen, el índice existe
-- y no sirve a nadie.

CREATE INDEX entidad_nombre_busqueda_idx ON entidad_nombre
  USING gin (to_tsvector('spanish', normalizar_busqueda(nombre_raw)));

CREATE INDEX entidad_busqueda_idx ON entidad
  USING gin (to_tsvector('spanish', normalizar_busqueda(nombre_preferido)));

CREATE INDEX convocante_grafia_busqueda_idx ON convocante_grafia
  USING gin (to_tsvector('spanish', normalizar_busqueda(
    nivel1_raw || ' ' || coalesce(nivel2_raw, '') || ' ' || coalesce(nivel3_raw, ''))));

CREATE INDEX organo_grafia_busqueda_idx ON organo_grafia
  USING gin (to_tsvector('spanish', normalizar_busqueda(organo_raw)));

CREATE INDEX concesion_busqueda_idx ON concesion
  USING gin (to_tsvector('spanish', normalizar_busqueda(
    convocatoria || ' ' || coalesce(descripcion_cooficial, ''))))
  WHERE valid_to IS NULL;

CREATE INDEX contrato_busqueda_idx ON contrato
  USING gin (to_tsvector('spanish', normalizar_busqueda(adjudicatario_raw)))
  WHERE valid_to IS NULL;

-- Una fila por `entidad` que case por alguna de sus grafías o por su
-- nombre preferido. `grafias_coincidentes` cuenta las filas de
-- `entidad_nombre` que casan y `veces_coincidentes` suma sus `veces`
-- (vigentes, `0008`); una entidad que casa sólo por `nombre_preferido`
-- sale con los dos a cero. El nombre preferido es siempre una de las
-- grafías (`entidad_nombre_preferido_observado`, `0008`), así que hoy
-- el segundo camino no añade filas; está porque el diseño lo pide y porque
-- es el índice que sirve a quien busque sólo por el nombre servido.
CREATE FUNCTION buscar_entidades(texto text)
RETURNS TABLE (
  clave                text,
  nif                  text,
  nombre_preferido     text,
  grafias_coincidentes bigint,
  veces_coincidentes   bigint
)
LANGUAGE sql STABLE
AS $$
  WITH por_grafia AS (
    SELECT n.entidad_clave, count(*) AS grafias, sum(n.veces) AS veces
    FROM entidad_nombre n
    WHERE to_tsvector('spanish', normalizar_busqueda(n.nombre_raw))
          @@ plainto_tsquery('spanish', normalizar_busqueda($1))
    GROUP BY n.entidad_clave
  ),
  por_nombre AS (
    SELECT p.clave
    FROM entidad p
    WHERE to_tsvector('spanish', normalizar_busqueda(p.nombre_preferido))
          @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  )
  SELECT e.clave, e.nif, e.nombre_preferido,
         coalesce(g.grafias, 0), coalesce(g.veces, 0)
  FROM entidad e
  LEFT JOIN por_grafia g ON g.entidad_clave = e.clave
  WHERE e.clave IN (SELECT entidad_clave FROM por_grafia
                    UNION ALL
                    SELECT clave FROM por_nombre)
  ORDER BY 5 DESC, 1
$$;

-- Una fila por `convocante` con alguna grafía cruda que case.
CREATE FUNCTION buscar_convocantes(texto text)
RETURNS TABLE (
  id                   bigint,
  nivel1               text,
  nivel2               text,
  nivel3               text,
  grafias_coincidentes bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT c.id, c.nivel1, c.nivel2, c.nivel3, count(*)
  FROM convocante c
  JOIN convocante_grafia g ON g.convocante_id = c.id
  WHERE to_tsvector('spanish', normalizar_busqueda(
          g.nivel1_raw || ' ' || coalesce(g.nivel2_raw, '') || ' ' || coalesce(g.nivel3_raw, '')))
        @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  GROUP BY c.id, c.nivel1, c.nivel2, c.nivel3
  ORDER BY 5 DESC, 1
$$;

-- Una fila por `organo` con alguna grafía cuyo `organo_raw` case.
CREATE FUNCTION buscar_organos(texto text)
RETURNS TABLE (
  nif_organo           text,
  grafias_coincidentes bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT g.nif_organo, count(*)
  FROM organo_grafia g
  WHERE to_tsvector('spanish', normalizar_busqueda(g.organo_raw))
        @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  GROUP BY g.nif_organo
  ORDER BY 2 DESC, 1
$$;

-- Una fila por par distinto `(id_convocatoria, convocatoria)` de las
-- concesiones VIGENTES que casan por el título o por su descripción
-- cooficial; `concesiones` cuenta esas filas vigentes.
CREATE FUNCTION buscar_convocatorias(texto text)
RETURNS TABLE (
  id_convocatoria bigint,
  convocatoria    text,
  concesiones     bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT c.id_convocatoria, c.convocatoria, count(*)
  FROM concesion c
  WHERE c.valid_to IS NULL
    AND to_tsvector('spanish', normalizar_busqueda(
          c.convocatoria || ' ' || coalesce(c.descripcion_cooficial, '')))
        @@ plainto_tsquery('spanish', normalizar_busqueda($1))
  GROUP BY c.id_convocatoria, c.convocatoria
  ORDER BY 3 DESC, 1, 2
$$;
