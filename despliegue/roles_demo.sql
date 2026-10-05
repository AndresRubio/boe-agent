-- Los dos roles de la copia de la demo (diseño 2026-10-01-demo-web §3).
-- Configuración de un clúster desechable, no esquema: por eso no está en
-- migraciones/ y no se aplica nunca a 5433. Idempotente: se puede correr dos veces.
-- Las claves no van aquí: las pone roles_demo.sh desde el entorno.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_paginas') THEN
        CREATE ROLE boe_demo_paginas LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_demo_chat') THEN
        CREATE ROLE boe_demo_chat LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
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

GRANT USAGE ON SCHEMA public TO boe_demo_paginas, boe_demo_chat;

ALTER ROLE boe_demo_paginas SET default_transaction_read_only = on;
ALTER ROLE boe_demo_paginas SET statement_timeout = '30s';
ALTER ROLE boe_demo_paginas SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET default_transaction_read_only = on;
ALTER ROLE boe_demo_chat SET statement_timeout = '10s';
ALTER ROLE boe_demo_chat SET idle_in_transaction_session_timeout = '30s';
ALTER ROLE boe_demo_chat SET temp_file_limit = '256MB';
ALTER ROLE boe_demo_chat SET work_mem = '16MB';

-- inicio del bloque que genera pregunta/esquema.py: no se edita a mano
GRANT SELECT ON public.actividades TO boe_demo_chat;
GRANT SELECT ON public.beneficiarios TO boe_demo_chat;
GRANT SELECT ON public.concesion TO boe_demo_chat;
GRANT SELECT ON public.contrato TO boe_demo_chat;
GRANT SELECT ON public.convocante TO boe_demo_chat;
GRANT SELECT ON public.convocante_grafia TO boe_demo_chat;
GRANT SELECT ON public.entidad TO boe_demo_chat;
GRANT SELECT ON public.entidad_nombre TO boe_demo_chat;
GRANT SELECT ON public.finalidades TO boe_demo_chat;
GRANT SELECT ON public.instrumentos TO boe_demo_chat;
GRANT SELECT ON public.objetivos TO boe_demo_chat;
GRANT SELECT ON public.organo TO boe_demo_chat;
GRANT SELECT ON public.organo_grafia TO boe_demo_chat;
GRANT SELECT ON public.regiones TO boe_demo_chat;
GRANT SELECT ON public.reglamentos TO boe_demo_chat;
GRANT SELECT ON public.ruta_convocatoria TO boe_demo_chat;
GRANT SELECT ON public.sectores TO boe_demo_chat;
GRANT SELECT ON public.v_adjudicacion TO boe_demo_chat;
GRANT SELECT ON public.v_cobertura TO boe_demo_chat;
GRANT SELECT ON public.v_concesion_rollup TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_composicion TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_concentracion_convocante TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_concentracion_organo TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_dependencia_beneficiario TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_fin_de_mes TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_pares_repetidos TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_procedimiento TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_ruta TO boe_demo_chat;
GRANT SELECT ON public.v_metrica_solapamiento TO boe_demo_chat;
GRANT SELECT ON public.v_retraso_publicacion TO boe_demo_chat;
GRANT SELECT ON public.v_ruta_convocatoria TO boe_demo_chat;
GRANT SELECT ON public.v_ventanas_barridas TO boe_demo_chat;
GRANT SELECT (documento_id, ventana) ON public.l0_documentos TO boe_demo_chat;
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
GRANT SELECT ON public.v_cobertura TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_composicion TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_concentracion_convocante TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_concentracion_organo TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_dependencia_beneficiario TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_fin_de_mes TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_pares_repetidos TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_procedimiento TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_ruta TO boe_demo_paginas;
GRANT SELECT ON public.v_metrica_solapamiento TO boe_demo_paginas;
GRANT SELECT ON public.v_retraso_publicacion TO boe_demo_paginas;
GRANT SELECT ON public.v_ruta_convocatoria TO boe_demo_paginas;
GRANT SELECT ON public.v_ventanas_barridas TO boe_demo_paginas;
GRANT EXECUTE ON FUNCTION public.buscar_adjudicatarios(text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.buscar_convocantes(text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.buscar_convocatorias(text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.buscar_entidades(text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.buscar_organos(text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.clave_adjudicatario(text,text) TO boe_demo_paginas, boe_demo_chat;
GRANT EXECUTE ON FUNCTION public.normalizar_busqueda(text) TO boe_demo_paginas, boe_demo_chat;
-- fin del bloque generado
