-- El rol de la tubería programada (diseño 2026-11-12-unidad-t2-tuberia-mac §2.2).
-- `boe_tuberia` lee, inserta y actualiza filas, y no puede crear, alterar ni borrar
-- nada: ni una tabla, ni una fila (ni DELETE ni TRUNCATE), ni una fila de `migracion`.
-- Por qué: un fallo de la tubería no puede aplicar una migración (F3) ni romper la
-- regla de sólo añadir. Sí puede hacer UPDATE de los valores de una fila versionada;
-- eso sólo lo impide el código (§8).
--
-- Configuración del servidor, no esquema: por eso no está en migraciones/ (DT2-3) y
-- no se aplica nunca desde ellas. Lo corre el dueño de la base, una vez en cada base
-- donde la tubería escribe, con `psql -d <base> -f despliegue/rol_tuberia.sql`.
-- Idempotente: se puede correr dos veces. No pone clave (un fichero sin variables de
-- psql corre igual en las pruebas y en 5433): la pone el dueño aparte con
-- `\password boe_tuberia`.
--
-- Los derechos se quedan en 5433. El volcado de la demo se toma sin privilegios
-- (`--no-privileges`), así que se restaura en 5434 y en AWS, donde el rol no existe
-- (§1.5, DT2-15, T2b).
--
-- Los derechos por defecto del final no llevan `FOR ROLE`: valen para lo que cree
-- quien corre este fichero. En 5433 es `boe`, el rol que aplica las migraciones, y
-- así una migración posterior llega al rol sin volver a correr el fichero.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'boe_tuberia') THEN
        CREATE ROLE boe_tuberia LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    END IF;
END
$$;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO boe_tuberia', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO boe_tuberia;

GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO boe_tuberia;
-- `migracion` sólo se lee: aplicar una migración es del dueño.
REVOKE INSERT, UPDATE ON public.migracion FROM boe_tuberia;

-- SELECT porque `pg_dump` lee el estado de una secuencia con SELECT.
GRANT SELECT, USAGE ON ALL SEQUENCES IN SCHEMA public TO boe_tuberia;

-- Los dos cerrojos consultivos que toma la tubería. PUBLIC los ejecuta en 5433 y los
-- pierde en las copias de la demo (`roles_demo.sql` los revoca).
GRANT EXECUTE ON FUNCTION pg_catalog.pg_try_advisory_lock(bigint),
                          pg_catalog.pg_advisory_xact_lock(bigint) TO boe_tuberia;

ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE ON TABLES TO boe_tuberia;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, USAGE ON SEQUENCES TO boe_tuberia;
