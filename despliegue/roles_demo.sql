-- Los dos roles de la copia de la demo (diseño 2026-10-01-demo-web §3).
-- Configuración de un clúster desechable, no esquema: por eso no está en
-- migraciones/ y no se aplica nunca a 5433. Idempotente: se puede correr dos veces.
-- Las claves no van aquí: las pone roles_demo.sh desde el entorno.
--
-- Desde DW-22 (2026-10-07) el chat no lee nada de public: lee el esquema demo_chat,
-- una vista por relación de su lista y un envoltorio por función, que tapan los NIF
-- de personas físicas como los tapa web/enlaces.py (diseño §4.2, "Masking in the
-- database"). Las páginas siguen leyendo public tal cual (DW-11).

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_paginas') THEN
        CREATE ROLE boe_demo_paginas LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_chat') THEN
        CREATE ROLE boe_demo_chat LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    -- El dueño de lo que hay en demo_chat (G1 §2.5): una vista corre con los derechos de
    -- su dueño y un SECURITY DEFINER con los del suyo; hasta G1 eran los del superusuario
    -- que corre este fichero. No entra (NOLOGIN) y de public lee justo lo que sus vistas
    -- tapan (concedido en el bucle de abajo), contrato (lo lee buscar_adjudicatarios) y
    -- ejecuta las funciones de la lista (el bloque generado); ni l0_paginas ni nada más.
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_definidor') THEN
        CREATE ROLE boe_demo_definidor NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

-- PUBLIC primero: por defecto puede ejecutar toda función de public y
-- conectarse y crear temporales en la base (medido en 5433: proacl y datacl NULL).
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC;
DO $$
BEGIN
    EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO boe_demo_paginas, boe_demo_chat',
                   current_database());
END
$$;
-- Lo que haría de los ajustes de abajo meras sugerencias, o dejaría al chat
-- matar las conexiones de las páginas.
REVOKE EXECUTE ON FUNCTION pg_catalog.set_config(text, text, boolean) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_terminate_backend(integer, bigint) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION pg_catalog.pg_cancel_backend(integer) FROM PUBLIC;
-- Tres familias más que PUBLIC ejecuta y un rol de sólo lectura no debe: las que
-- vuelcan tablas o la base entera a XML en memoria (un SELECT database_to_xml(...)
-- agotó la memoria y tumbó la copia), la que escribe en el WAL
-- (pg_logical_emit_message: cerca de 1 GB desde un SELECT) y los candados de aviso
-- (pg_advisory_* y pg_try_advisory_*: uno de sesión sobrevive al ROLLBACK y bloquea
-- a quien pida el mismo número). Por nombre y con todas sus sobrecargas, que las hay (con o sin
-- esquema, con cursor, por consulta, de uno o de dos enteros).
DO $$
DECLARE
    f record;
BEGIN
    FOR f IN
        SELECT oid::regprocedure AS firma FROM pg_proc
        WHERE pronamespace = 'pg_catalog'::regnamespace
          AND (proname LIKE '%\_to\_xml' OR proname LIKE '%\_to\_xmlschema'
               OR proname LIKE '%\_to\_xml\_and\_xmlschema'
               OR proname = 'pg_logical_emit_message'
               OR proname LIKE 'pg\_advisory%' OR proname LIKE 'pg\_try\_advisory%')
    LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', f.firma);
    END LOOP;
END
$$;

GRANT USAGE ON SCHEMA public TO boe_demo_paginas;
-- El chat, fuera de public (DW-22). PostgreSQL 15+ da USAGE en public a PUBLIC
-- (medido: '=U/pg_database_owner'): sin quitárselo, el chat lo heredaría. Los REVOKE
-- de abajo quitan lo que una versión anterior de este fichero le dio (una base ya
-- configurada, como 5434, vuelve a pasar por aquí); el de tablas se lleva también los
-- permisos de columna (l0_documentos). Lo único que conserva en public es el EXECUTE de
-- las funciones que llaman sus vistas (bloque generado), y sin USAGE no puede nombrarlas.
REVOKE USAGE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM boe_demo_chat;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM boe_demo_chat;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM boe_demo_chat;
-- El dueño de demo_chat empieza de cero cada vez (G1 §2.5): lo que una versión anterior
-- le dio, o una relación que salió de la lista del chat, no le sobrevive. Lo suyo se le
-- vuelve a dar abajo: contrato aquí, las funciones en el bloque generado y lo que tapan sus
-- vistas en el bucle.
REVOKE ALL ON SCHEMA public FROM boe_demo_definidor;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM boe_demo_definidor;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM boe_demo_definidor;
GRANT USAGE ON SCHEMA public TO boe_demo_definidor;
GRANT SELECT ON public.contrato TO boe_demo_definidor;

ALTER ROLE boe_demo_paginas SET default_transaction_read_only = on;
ALTER ROLE boe_demo_paginas SET statement_timeout = '30s';
ALTER ROLE boe_demo_paginas SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET default_transaction_read_only = on;
ALTER ROLE boe_demo_chat SET statement_timeout = '10s';
ALTER ROLE boe_demo_chat SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET temp_file_limit = '256MB';
ALTER ROLE boe_demo_chat SET work_mem = '16MB';
-- G1 §2.4: la app deja pasar una pregunta a la vez, y el evaluador puede correr al lado;
-- cuatro conexiones bastan y una avalancha no las acumula. Sin candados que esperar y sin
-- obreros paralelos: una consulta del chat no multiplica su trabajo por los núcleos.
ALTER ROLE boe_demo_chat CONNECTION LIMIT 4;
ALTER ROLE boe_demo_chat SET lock_timeout = '2s';
ALTER ROLE boe_demo_chat SET max_parallel_workers_per_gather = 0;
-- El SQL del modelo no cambia: `FROM concesion` es demo_chat.concesion.
ALTER ROLE boe_demo_chat SET search_path = demo_chat;

-- demo_chat se borra y se rehace entero: lo que tiene es exactamente lo que dice este
-- fichero, también tras quitar una relación de la lista, y correrlo dos veces da lo mismo.
DROP SCHEMA IF EXISTS demo_chat CASCADE;
CREATE SCHEMA demo_chat;
GRANT USAGE ON SCHEMA demo_chat TO boe_demo_chat;

-- La máscara de web/enlaces.py (enmascarar_personas) en SQL: cada NIF de persona física
-- dentro del texto, como token entero (ni pegado a [0-9A-Za-z] ni troceado), pasa a
-- '****' + sus caracteres 5.º a 8.º en mayúsculas + '*': 12345678Z → ****5678*,
-- nif:X1234567L → nif:****4567*, 12.345.678-Z → ****5678*, K1234567A → ****4567*. Lo demás
-- queda igual: un CIF, una máscara, MOVILIDAD (forma de M sin dígito, A1). NULL es NULL
-- (Python da ''). Un test la compara con la de Python sobre las cadenas de test_enlaces.py
-- y miles al azar.
--
-- Dos pasadas, como en Python. Una es un solo regexp_replace con las formas de
-- _CON_SEPARADORES (que cubren también el DNI y el NIE sin separadores de _TOKEN): 8 dígitos
-- con puntos y guion, o X/Y/Z y 7 dígitos con puntos y guiones (las dos de Python en una
-- rama, que sólo difieren en lo que va antes del segundo dígito); la del espacio ante una
-- letra de control en mayúscula; y, desde C7, los 8 dígitos en grupos de 2, 3 y 3 o de 4 y
-- 4 separados por espacios o guiones, con la letra pegada o tras un guion. Delante de
-- todas, el prefijo ES pegado (C7), en cualquier caja, que vuelve tal cual en \1. En la
-- misma posición sólo una rama puede casar, así que el «más largo» de PostgreSQL y el
-- «primero» de Python eligen lo mismo; los grupos que no casan dan '' en el reemplazo, y
-- son nueve, los que admite regexp_replace. El residuo es el de Python: un grupo, un
-- espacio y una letra (12 345 678 Z) no se tapan.
--
-- Revisión adversaria (2026-10-18), igual que en Python: un `*` es un borde como otro
-- (**12345678Z**); el NIE admite un espacio tras la X, Y o Z y la inicial en minúscula
-- también con el espacio ante la letra (X 1234567L, x 1234567 L); un punto puede ir ante la
-- letra (12.345.678.Z); los grupos de 2, 3 y 3 admiten comas (12,345,678Z); y los prefijos
-- pegados son ES, NIF, DNI y NIE, en cualquier caja, también ante K/L/M. Ninguno añade un
-- grupo de captura. Lo que se sabe que no tapa (cifras que no son ASCII, separadores que
-- no son espacio, guion, punto o coma) está en el comentario de _CON_SEPARADORES.
--
-- La otra pasada, enmascarar_rgat, tapa los K/L/M del RGAT de _TOKEN, cuyo cuerpo admite
-- letras: la máscara las pone en mayúsculas, y regexp_replace no cambia una letra de caja,
-- así que va aparte y sólo se llama si el texto tiene uno. Corre antes que la de los
-- separadores, al revés que en Python, y da lo mismo: los bordes impiden que un token de una
-- pise uno de la otra, y una máscara no deja casar nada a su lado: sus cuatro cifras van
-- entre `*` y ninguna forma acepta un `*` tras una cifra. Su prefijo pegado (ES, NIF, DNI,
-- NIE) vuelve tal cual en token[1].
--
-- LANGUAGE sql de una sola expresión, sin STRICT: el planificador la despliega en la
-- consulta (una llamada por fila costaría segundos en concesion). Sin un dígito no hay NIF
-- de persona que tapar, y el texto sale sin pasar por ninguna expresión regular.
CREATE FUNCTION demo_chat.enmascarar_rgat(texto text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
AS $$
    SELECT string_agg(t.trozo || coalesce(coalesce(m.token[1], '') || '****'
                                          || upper(substr(m.token[2], 5, 4)) || '*', ''),
                      '' ORDER BY t.n)
    FROM unnest(regexp_split_to_array(texto,
             '(?<![0-9A-Za-z])(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?[KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z](?![0-9A-Za-z])'
         )) WITH ORDINALITY AS t (trozo, n)
    LEFT JOIN regexp_matches(texto,
             '(?<![0-9A-Za-z])([Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?([KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z])(?![0-9A-Za-z])',
             'g') WITH ORDINALITY AS m (token, n) USING (n)
$$;

CREATE FUNCTION demo_chat.enmascarar(texto text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
    SELECT CASE WHEN texto !~ '[0-9]' THEN texto ELSE regexp_replace(
        CASE WHEN texto ~ '(?<![0-9A-Za-z])(?:[Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?[KLMklm](?=[0-9A-Za-z]{0,6}[0-9])[0-9A-Za-z]{7}[A-Za-z](?![0-9A-Za-z])'
             THEN demo_chat.enmascarar_rgat(texto) ELSE texto END,
        '(?<![0-9A-Za-z])([Ee][Ss]|[Nn][Ii][FfEe]|[Dd][Nn][Ii])?(?:'
            '(?:[0-9]\.?|[XYZxyz][- ]?)[0-9]\.?[0-9]\.?[0-9]\.?([0-9])\.?([0-9])\.?([0-9])\.?([0-9])[-.]?[A-Za-z]'
            '|(?:[XYZxyz][- ]?[0-9]{3}|[0-9]{4})([0-9]{4}) [TRWAGMYFPDXBNJZSQVHLCKE]'
            '|[0-9]{2}[-, ][0-9]{2}([0-9])[-, ]([0-9]{3})-?[A-Za-z]'
            '|[0-9]{4}[- ]([0-9]{4})-?[A-Za-z]'
        ')(?![0-9A-Za-z])',
        '\1****\2\3\4\5\6\7\8\9*', 'g') END
$$;

-- Los seis índices de 0018 otra vez, sobre el texto tapado: las búsquedas del chat casan
-- sólo con él (abajo). Viven en public, junto a su tabla, y dependen de demo_chat.enmascarar,
-- así que el DROP SCHEMA de arriba se los lleva y aquí se rehacen. Cada expresión es,
-- carácter por carácter, la de su envoltorio: si divergen, el índice no sirve y la búsqueda
-- recorre la tabla.
CREATE INDEX entidad_nombre_busqueda_tapada_idx ON public.entidad_nombre
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(nombre_raw))));
CREATE INDEX entidad_busqueda_tapada_idx ON public.entidad
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(nombre_preferido))));
CREATE INDEX convocante_grafia_busqueda_tapada_idx ON public.convocante_grafia
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(
        nivel1_raw || ' ' || coalesce(nivel2_raw, '') || ' ' || coalesce(nivel3_raw, '')))));
CREATE INDEX organo_grafia_busqueda_tapada_idx ON public.organo_grafia
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(organo_raw))));
CREATE INDEX concesion_busqueda_tapada_idx ON public.concesion
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(
        convocatoria || ' ' || coalesce(descripcion_cooficial, '')))))
    WHERE valid_to IS NULL;
CREATE INDEX contrato_busqueda_tapada_idx ON public.contrato
    USING gin (to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(adjudicatario_raw))))
    WHERE valid_to IS NULL;

-- Los siete envoltorios de pregunta/esquema.py:FUNCIONES: la firma y las columnas de la
-- función de public, SECURITY DEFINER (leen public como el dueño de este fichero), y cada
-- columna de texto tapada. Escritos a mano: son siete y su forma no cambia; un test
-- compara pg_get_function_arguments y pg_get_function_result con los de public.
--
-- Los cinco buscar_* no llaman a la función de public: copian su cuerpo (0018 y 0024,
-- congeladas) y casan sólo con el texto TAPADO, por los índices de arriba. Llamar a
-- public.buscar_* buscaba sobre el crudo, y la fila que volvía confirmaba un NIF escrito
-- dentro de un nombre al adivinarlo entero (10.000 candidatos con los cuatro dígitos que
-- deja ver la máscara). Casar con el crudo y comprobar después sobre lo tapado cerraba eso,
-- pero sólo la conjetura buena hacía el trabajo de la comprobación, y clock_timestamp() la
-- distinguía en una sola consulta (revisión de la tarea 18). El texto tapado no tiene los
-- dígitos ocultos ni la letra: ni lo que vuelve ni lo que cuesta dependen de ellos. Sólo se
-- tapa el documento, nunca la pregunta. Respecto de las migraciones cambian el texto que
-- casa, los nombres calificados, `texto` por `$1` y el orden (abajo); un test compara cada
-- envoltorio con su función de public, tapada, en búsquedas sin dígitos.
--
-- El ORDER BY repite el de la función de public, pero sobre lo tapado (las columnas de t)
-- y con todas las columnas detrás para desempatar: el orden de la de public sale de la
-- clave cruda, y dejarlo diría en qué orden van los dígitos que la máscara oculta.
CREATE FUNCTION demo_chat.buscar_adjudicatarios(texto text)
    RETURNS TABLE(clave text, nif text, nombre text, grafias_coincidentes bigint,
                  adjudicaciones bigint, con_ficha boolean, documento_id text, lote text)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    WITH coincidentes AS (
        SELECT c.documento_id, c.lote, c.adjudicatario_raw, c.nif_adjudicatario,
               (c.nif_adjudicatario IS NOT NULL
                AND c.nif_adjudicatario NOT LIKE '%*%') AS completo
        FROM public.contrato c
        WHERE c.valid_to IS NULL
          AND to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(c.adjudicatario_raw)))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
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
    ),
    b (clave, nif, nombre, grafias_coincidentes, adjudicaciones, con_ficha,
       documento_id, lote) AS (
        SELECT 'nif:' || nif_mayusculas, nif_mayusculas, preferida, grafias, filas,
               true, NULL::text, NULL::text
        FROM por_nif
        UNION ALL
        SELECT NULL::text, nif_adjudicatario, adjudicatario_raw, 1::bigint, 1::bigint,
               false, documento_id, lote
        FROM coincidentes
        WHERE NOT completo
    )
    SELECT t.* FROM (
        SELECT demo_chat.enmascarar(b.clave) AS clave, demo_chat.enmascarar(b.nif) AS nif,
               demo_chat.enmascarar(b.nombre) AS nombre, b.grafias_coincidentes,
               b.adjudicaciones, b.con_ficha, demo_chat.enmascarar(b.documento_id) AS documento_id,
               demo_chat.enmascarar(b.lote) AS lote
        FROM b
    ) AS t
    ORDER BY t.adjudicaciones DESC, t.con_ficha DESC, t.clave, t.nombre COLLATE "C", t.nif,
             t.documento_id, t.lote, t.grafias_coincidentes
$$;

CREATE FUNCTION demo_chat.buscar_convocantes(texto text)
    RETURNS TABLE(id bigint, nivel1 text, nivel2 text, nivel3 text, grafias_coincidentes bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT c.id, demo_chat.enmascarar(c.nivel1) AS nivel1,
               demo_chat.enmascarar(c.nivel2) AS nivel2,
               demo_chat.enmascarar(c.nivel3) AS nivel3, count(*) AS grafias_coincidentes
        FROM public.convocante c
        JOIN public.convocante_grafia g ON g.convocante_id = c.id
        WHERE to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(
                g.nivel1_raw || ' ' || coalesce(g.nivel2_raw, '') || ' ' || coalesce(g.nivel3_raw, ''))))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
        GROUP BY c.id, c.nivel1, c.nivel2, c.nivel3
    ) AS t
    ORDER BY t.grafias_coincidentes DESC, t.id, t.nivel1, t.nivel2, t.nivel3
$$;

CREATE FUNCTION demo_chat.buscar_convocatorias(texto text)
    RETURNS TABLE(id_convocatoria bigint, convocatoria text, concesiones bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT c.id_convocatoria, demo_chat.enmascarar(c.convocatoria) AS convocatoria,
               count(*) AS concesiones
        FROM public.concesion c
        WHERE c.valid_to IS NULL
          AND to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(
                c.convocatoria || ' ' || coalesce(c.descripcion_cooficial, ''))))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
        GROUP BY c.id_convocatoria, c.convocatoria
    ) AS t
    ORDER BY t.concesiones DESC, t.id_convocatoria, t.convocatoria
$$;

CREATE FUNCTION demo_chat.buscar_entidades(texto text)
    RETURNS TABLE(clave text, nif text, nombre_preferido text, grafias_coincidentes bigint,
                  veces_coincidentes bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    WITH por_grafia AS (
        SELECT n.entidad_clave, count(*) AS grafias, sum(n.veces) AS veces
        FROM public.entidad_nombre n
        WHERE to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(n.nombre_raw)))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
        GROUP BY n.entidad_clave
    ),
    por_nombre AS (
        SELECT p.clave
        FROM public.entidad p
        WHERE to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(p.nombre_preferido)))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
    )
    SELECT t.* FROM (
        SELECT demo_chat.enmascarar(e.clave) AS clave, demo_chat.enmascarar(e.nif) AS nif,
               demo_chat.enmascarar(e.nombre_preferido) AS nombre_preferido,
               coalesce(g.grafias, 0) AS grafias_coincidentes,
               coalesce(g.veces, 0) AS veces_coincidentes
        FROM public.entidad e
        LEFT JOIN por_grafia g ON g.entidad_clave = e.clave
        WHERE e.clave IN (SELECT entidad_clave FROM por_grafia
                          UNION ALL
                          SELECT clave FROM por_nombre)
    ) AS t
    ORDER BY t.veces_coincidentes DESC, t.clave, t.nif, t.nombre_preferido,
             t.grafias_coincidentes
$$;

CREATE FUNCTION demo_chat.buscar_organos(texto text)
    RETURNS TABLE(nif_organo text, grafias_coincidentes bigint)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT t.* FROM (
        SELECT demo_chat.enmascarar(g.nif_organo) AS nif_organo, count(*) AS grafias_coincidentes
        FROM public.organo_grafia g
        WHERE to_tsvector('spanish', public.normalizar_busqueda(demo_chat.enmascarar(g.organo_raw)))
              @@ plainto_tsquery('spanish', public.normalizar_busqueda(texto))
        GROUP BY g.nif_organo
    ) AS t
    ORDER BY t.grafias_coincidentes DESC, t.nif_organo
$$;

CREATE FUNCTION demo_chat.clave_adjudicatario(nif text, nombre text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT demo_chat.enmascarar(public.clave_adjudicatario(nif, nombre))
$$;

CREATE FUNCTION demo_chat.normalizar_busqueda(texto text) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT demo_chat.enmascarar(public.normalizar_busqueda(texto))
$$;

-- Una función nace ejecutable por PUBLIC: sólo el chat ejecuta las de demo_chat. Las
-- vistas llaman a las dos de la máscara, y PostgreSQL pide EXECUTE a quien consulta.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA demo_chat FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA demo_chat TO boe_demo_chat;

-- inicio del bloque que genera pregunta/esquema.py: no se edita a mano
GRANT SELECT ON public.cola_de_trabajo TO boe_demo_paginas;
GRANT SELECT ON public.concesion TO boe_demo_paginas;
GRANT SELECT ON public.contrato TO boe_demo_paginas;
GRANT SELECT ON public.contrato_cuarentena TO boe_demo_paginas;
GRANT SELECT ON public.convocante TO boe_demo_paginas;
GRANT SELECT ON public.convocante_grafia TO boe_demo_paginas;
GRANT SELECT ON public.cuarentena TO boe_demo_paginas;
GRANT SELECT ON public.entidad TO boe_demo_paginas;
GRANT SELECT ON public.entidad_nombre TO boe_demo_paginas;
GRANT SELECT ON public.l0_paginas TO boe_demo_paginas;
GRANT SELECT ON public.observaciones_boe TO boe_demo_paginas;
GRANT SELECT ON public.organo TO boe_demo_paginas;
GRANT SELECT ON public.organo_grafia TO boe_demo_paginas;
GRANT SELECT ON public.ruta_convocatoria TO boe_demo_paginas;
GRANT SELECT ON public.v_adjudicacion TO boe_demo_paginas;
GRANT SELECT ON public.v_adjudicacion_pyme TO boe_demo_paginas;
GRANT SELECT ON public.v_cobertura TO boe_demo_paginas;
GRANT SELECT ON public.v_cobertura_paginas TO boe_demo_paginas;
GRANT SELECT ON public.v_cpv_anuncio TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_composicion TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_concentracion_convocante TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_concentracion_organo TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_concentracion_organo_top3 TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_cpv TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_dependencia_adjudicatario TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_dependencia_beneficiario TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_fin_de_mes TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_pares_organo_adjudicatario TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_pares_repetidos TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_procedimiento TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_pyme TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_ruta TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_solapamiento TO boe_demo_paginas;
GRANT SELECT ON public.v_retraso_convocante TO boe_demo_paginas;
GRANT SELECT ON public.v_retraso_publicacion TO boe_demo_paginas;
GRANT SELECT ON public.v_ruta_convocatoria TO boe_demo_paginas;
GRANT SELECT ON public.v_ventanas_barridas TO boe_demo_paginas;
DO $$ BEGIN IF to_regclass('public.corrida') IS NOT NULL THEN GRANT SELECT (id, hoy, acabada_en, resultado) ON public.corrida TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_cobertura') IS NOT NULL THEN GRANT SELECT ON public.mv_cobertura TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_cobertura_paginas') IS NOT NULL THEN GRANT SELECT ON public.mv_cobertura_paginas TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_composicion') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_composicion TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_concentracion_convocante') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_concentracion_convocante TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_concentracion_organo') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_concentracion_organo TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_concentracion_organo_top3') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_concentracion_organo_top3 TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_cpv') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_cpv TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_dependencia_adjudicatario') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_dependencia_adjudicatario TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_dependencia_beneficiario') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_dependencia_beneficiario TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_fin_de_mes') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_fin_de_mes TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_pares_organo_adjudicatario') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_pares_organo_adjudicatario TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_pares_repetidos') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_pares_repetidos TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_procedimiento') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_procedimiento TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_pyme') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_pyme TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_ruta') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_ruta TO boe_demo_paginas; END IF; END $$;
DO $$ BEGIN IF to_regclass('public.mv_metrica_solapamiento') IS NOT NULL THEN GRANT SELECT ON public.mv_metrica_solapamiento TO boe_demo_paginas; END IF; END $$;
GRANT EXECUTE ON FUNCTION public.buscar_adjudicatarios(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.buscar_convocantes(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.buscar_convocatorias(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.buscar_entidades(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.buscar_organos(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.clave_adjudicatario(text,text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.normalizar_busqueda(text) TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.clave_adjudicatario(text,text) TO boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.buscar_adjudicatarios(text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.buscar_convocantes(text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.buscar_convocatorias(text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.buscar_entidades(text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.buscar_organos(text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.clave_adjudicatario(text,text) TO boe_demo_definidor;
GRANT EXECUTE ON FUNCTION public.normalizar_busqueda(text) TO boe_demo_definidor;
SET boe_demo.relaciones_del_chat = '
actividades
beneficiarios
concesion -content_hash -fila_hash -importe
convocante
convocante_grafia
entidad
entidad_nombre
finalidades
instrumentos
objetivos
organo
organo_grafia
regiones
reglamentos
ruta_convocatoria
sectores
v_adjudicacion -importe_adjudicacion
v_anuncio_publicado
v_cobertura
v_concesion_rollup
v_metrica_composicion
v_metrica_concentracion_convocante
v_metrica_concentracion_organo
v_metrica_dependencia_beneficiario
v_metrica_fin_de_mes
v_metrica_pares_repetidos
v_metrica_procedimiento
v_metrica_ruta
v_metrica_solapamiento
v_retraso_publicacion
v_ruta_convocatoria
v_ventanas_barridas
';
-- fin del bloque generado

-- Las vistas del chat, una por línea de la lista que acaba de poner el bloque generado:
-- demo_chat.<relación> con las columnas de public.<relación>, en su orden, con su nombre y
-- su tipo, y cada una de texto (categoría S del catálogo: text, character, varchar)
-- pasada por demo_chat.enmascarar y devuelta a su tipo; las demás, tal cual. Las columnas
-- que la línea nombra tras un guion (v_adjudicacion -importe_adjudicacion) no entran; una
-- palabra sin guion tras la relación, o una columna que no tiene, para el script. (Hasta
-- B10 una línea podía elegir columnas, l0_documentos documento_id ventana; el día de un
-- anuncio es ahora v_anuncio_publicado, entera.) Del catálogo y no a mano: una columna
-- nueva queda cubierta sin tocar este fichero. Una columna de otra categoría que la de
-- texto, número, fecha, intervalo o booleano (un array, un jsonb, un tsvector, que
-- llevarían un NIF dentro sin que la máscara lo viera) para el script: se decide a mano,
-- no se cuela.
--
-- Una vista lee las tablas y vistas de public con los permisos de su dueño, así que el chat
-- no necesita ninguno sobre ellas; las funciones que llama, en cambio, se comprueban como
-- quien consulta (de ahí el EXECUTE de clave_adjudicatario en el bloque generado). El
-- filtro que el modelo escriba sobre una columna se aplica a lo tapado, que es lo único que
-- la vista expone.
DO $$
DECLARE
    linea text;
    palabras text[];
    relacion text;
    excluidas text[];
    columnas text;
    raras text;
BEGIN
    FOR linea IN
        SELECT l FROM regexp_split_to_table(
            btrim(current_setting('boe_demo.relaciones_del_chat'), E'\n'), E'\n') AS l
    LOOP
        palabras := string_to_array(linea, ' ');
        relacion := palabras[1];
        IF EXISTS (SELECT FROM unnest(palabras[2:]) AS p WHERE p NOT LIKE '-_%') THEN
            RAISE EXCEPTION 'public.%: tras la relación sólo van columnas excluidas (-columna): %',
                relacion, palabras[2:];
        END IF;
        excluidas := ARRAY(SELECT substr(p, 2) FROM unnest(palabras[2:]) AS p);
        IF (SELECT count(*) FROM pg_attribute a
             WHERE a.attrelid = format('public.%I', relacion)::regclass
               AND a.attnum > 0 AND NOT a.attisdropped
               AND a.attname = ANY (excluidas)) < cardinality(excluidas) THEN
            RAISE EXCEPTION 'public.%: no tiene las columnas que excluye %', relacion, excluidas;
        END IF;
        SELECT string_agg(format('%I %s', a.attname, format_type(a.atttypid, a.atttypmod)), ', ')
          INTO raras
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('public.%I', relacion)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluidas)
           AND t.typcategory NOT IN ('S', 'N', 'D', 'T', 'B');
        IF raras IS NOT NULL THEN
            RAISE EXCEPTION 'public.%: columnas que la máscara no sabe tapar: %', relacion, raras;
        END IF;
        SELECT string_agg(
                   CASE WHEN t.typcategory = 'S'
                        THEN format('demo_chat.enmascarar(%1$I)::%2$s AS %1$I',
                                    a.attname, format_type(a.atttypid, a.atttypmod))
                        ELSE quote_ident(a.attname) END,
                   ', ' ORDER BY a.attnum)
          INTO columnas
          FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid
         WHERE a.attrelid = format('public.%I', relacion)::regclass
           AND a.attnum > 0 AND NOT a.attisdropped
           AND NOT a.attname = ANY (excluidas);
        IF columnas IS NULL THEN
            RAISE EXCEPTION 'public.%: no le queda ninguna columna', relacion;
        END IF;
        EXECUTE format('CREATE VIEW demo_chat.%I AS SELECT %s FROM public.%I',
                       relacion, columnas, relacion);
        EXECUTE format('GRANT SELECT ON demo_chat.%I TO boe_demo_chat', relacion);
        -- Lo que la vista lee de public, para su dueño (G1 §2.5): la relación entera, también
        -- con columnas excluidas (los buscar_* leen public.concesion como él; lo que no ve el
        -- chat lo quita su vista, no este permiso). Lo que las páginas no leen
        -- (v_concesion_rollup, las taxonomías, v_anuncio_publicado) no le llega por ser su
        -- miembro.
        EXECUTE format('GRANT SELECT ON public.%I TO boe_demo_definidor', relacion);
    END LOOP;
END
$$;
RESET boe_demo.relaciones_del_chat;

-- G1 §2.5: todo lo que demo_chat tiene pasa a boe_demo_definidor, al final, cuando ya está
-- todo creado (también lo del bloque generado). Un test cuenta que no queda nada del
-- superusuario. USAGE en demo_chat para que los envoltorios, corriendo como su dueño,
-- puedan nombrar demo_chat.enmascarar.
GRANT USAGE ON SCHEMA demo_chat TO boe_demo_definidor;
DO $$
DECLARE
    o record;
BEGIN
    FOR o IN
        SELECT format('ALTER VIEW demo_chat.%I OWNER TO boe_demo_definidor', relname) AS orden
        FROM pg_class WHERE relnamespace = 'demo_chat'::regnamespace AND relkind = 'v'
        UNION ALL
        SELECT format('ALTER FUNCTION %s OWNER TO boe_demo_definidor', oid::regprocedure)
        FROM pg_proc WHERE pronamespace = 'demo_chat'::regnamespace
    LOOP
        EXECUTE o.orden;
    END LOOP;
END
$$;
