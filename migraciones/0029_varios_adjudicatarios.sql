-- 0029_varios_adjudicatarios.sql -- un lote puede tener varios adjudicatarios,
-- y cada uno es su propio contrato vigente (unidad S9c).
--
-- Diseño: `docs/superpowers/specs/2026-10-01-unidad-s9c-varios-adjudicatarios-design.md`
-- (§1 medido, §2.1 el grano, §2.2 el dinero, §6 las decisiones).
--
-- ## (a) Lo medido
--
-- Medido en 5433 después de la reproyección de enero y febrero de 2025 de
-- S9b (2026-09-30/10-01, sólo lectura): el parser sacó 1.648 contratos y
-- quedaban 1.542 vigentes, **106 adjudicatarios perdidos**. 20 lotes de 4
-- anuncios tienen varios adjudicatarios, 126 filas: `BOE-B-2025-6071` (6
-- lotes, 72), `BOE-B-2025-2696` (5 lotes, 35), `BOE-B-2025-105` (8 lotes,
-- 17, todos a 0,00) y `BOE-B-2025-1075` (1 lote, 2). De 220 versiones
-- cerradas, **213 las cerró otro adjudicatario del mismo lote** (el baile de
-- las dos corridas del 2026-09-30) y 7 el mismo adjudicatario (el reparseo
-- de S6b, legítimo). En cada anuncio el número de campos `Nombre` del bloque
-- de adjudicatarios es el de adjudicatarios parseados: el parser no pierde
-- ninguno, así que 106 es exacto. 87 adjudicatarios llevan el NIF
-- enmascarado (`****1234*`) y ningún lote repite máscara. La clave de (c)
-- es única sobre los 1.648 contratos parseados.
--
-- ## (b) El comentario de `0010` sobre el grano queda superado
--
-- `0010` declara "un solo contrato vigente por documento y lote"
-- (`contrato_vigente_unico` sobre `(documento_id, coalesce(lote, '-'))`).
-- Con varios adjudicatarios en un lote, cada uno cerraba al anterior y sólo
-- quedaba vigente el último, y **cada reproyección los volvía a cambiar de
-- sitio**. `0010` está aplicada y congelada, así que su comentario no se
-- toca: queda superado por éste. Su razón para el `coalesce` sigue en pie.
--
-- ## (c) Las decisiones del dueño
--
-- - **DS9c-1** (2026-09-30): el grano es `(documento_id, lote, clave del
--   adjudicatario)`, y la clave es el NIF y, si no lo hay, el nombre.
-- - **DS9c-4** (2026-10-01): un NIF enmascarado no es un NIF; la clave cae al
--   nombre. Dos personas distintas pueden compartir máscara.
-- - **DS9c-5** (2026-10-01): un lote compartido cuyos adjudicatarios no
--   tienen ninguno clave cuenta como `sin clave`, no como compartido. Lo
--   aplican las vistas de abajo.
-- - **DS9c-3** (2026-09-30): las 213 versiones falsas de 5433 se borran,
--   pero **no aquí**: una migración nunca borra. Es una transacción aparte,
--   impresa antes de confirmar, después de fusionar (diseño §2.3).
--
-- ## (d) La clave, definida una vez
--
-- `clave_adjudicatario(nif, nombre)`: el nombre cuando el NIF falta o lleva
-- la máscara, y `upper(nif)` si no (`upper` porque la fuente varía la caja,
-- `0025` §(b)). `IMMUTABLE` porque va en la expresión de un índice. La
-- llaman el índice, `db/contratos.py` y las vistas; quien ordene por ella lo
-- hace con `COLLATE "C"`. Que nadie la copie: dos definiciones de quién es
-- el mismo adjudicatario discreparían en silencio.
--
-- El índice nuevo no puede fallar sobre los datos de hoy: su clave es más
-- ancha que la vieja, así que lo que no chocaba antes tampoco choca ahora.

CREATE FUNCTION clave_adjudicatario(nif text, nombre text)
RETURNS text
LANGUAGE sql IMMUTABLE
AS $$
  SELECT CASE WHEN nif IS NULL OR nif LIKE '%*%' THEN nombre ELSE upper(nif) END
$$;

DROP INDEX contrato_vigente_unico;

CREATE UNIQUE INDEX contrato_vigente_unico
  ON contrato (documento_id, coalesce(lote, '-'),
               clave_adjudicatario(nif_adjudicatario, adjudicatario_raw))
  WHERE valid_to IS NULL;

-- ---------------------------------------------------------------------------
-- Las vistas: el dinero de un lote compartido cuenta una vez (diseño §2.2).
-- Las escribe la tarea 3 de S9c a continuación de esta línea.
-- ---------------------------------------------------------------------------
