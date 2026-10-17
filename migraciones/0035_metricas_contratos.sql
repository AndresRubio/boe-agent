-- 0035_metricas_contratos.sql -- las tres métricas de concentración que el
-- libro de concesiones tiene desde `0019` y el de contratos no: el top-3 del
-- órgano, la dependencia del adjudicatario y los pares órgano→adjudicatario
-- que se repiten (unidad A5).
--
-- Diseño: `docs/superpowers/specs/2026-10-17-unidad-a5-metricas-contratos-design.md`
-- (§1 lo medido, DA5-1 a DA5-4 las decisiones, §4 lo que fijan los tests).
-- `pendientes.md` A5: `postproceso/04-metricas.md` pide las tres "en los dos
-- libros", y en contratos sólo había `v_metrica_concentracion_organo` (top-1
-- y HHI).
--
-- ## (a) Tres vistas nuevas, y ninguna de antes cambia (DA5-1)
--
-- El sitio obvio de `euros_top3` es una columna más de
-- `v_metrica_concentracion_organo`. No se toma: el chat lee esa vista,
-- `pregunta/esquema.texto_del_esquema` saca sus columnas del catálogo, y una
-- columna nueva cambia la huella del prompt (`3ef39f777eb8`), lo que obliga a
-- re-hornear y re-puntuar el modelo (C8, decisión del dueño). Las tres vistas
-- de aquí no están en `esquema.VISTAS`: el chat no las ve y su huella no se
-- mueve. Las lee el rol de las páginas (`RELACIONES_PAGINAS` y el bloque
-- generado de `despliegue/roles_demo.sql`). Cuando C8 re-hornee el chat,
-- `euros_top3` puede pasar a `v_metrica_concentracion_organo` y la primera
-- vista de aquí desaparecer.
--
--   v_metrica_concentracion_organo_top3   una fila por órgano con contratos vigentes:
--     nif_organo, adjudicatarios, euros, euros_top3
--   v_metrica_dependencia_adjudicatario   una fila por adjudicatario con clave:
--     nif, contratos, organos, euros, euros_organo_principal, organo_principal,
--     euros_compartidos
--   v_metrica_pares_organo_adjudicatario  una fila por (órgano, adjudicatario con clave):
--     nif_organo, nif, contratos, anuncios, meses_distintos, euros, euros_compartidos
--
-- `libro` va delante en las tres, como en toda métrica (`0019`), y ninguna
-- define una cifra de cobertura (`tests/db/test_definiciones_vigentes.py`).
--
-- ## (b) El dinero y la clave son los de `v_metrica_concentracion_organo` (DA5-2)
--
-- La clave del adjudicatario es `upper(nif_adjudicatario)` sobre las filas con
-- `NOT adjudicatario_sin_clave`. Las filas sin clave no entran en las dos
-- vistas por adjudicatario ni en el reparto del top-3; sí en el `euros` del
-- órgano, que es su total. Las compañeras ya las cuentan (`adjudicatario sin
-- clave`, `dinero sin clave`), así que `v_cobertura` no gana ninguna fila. Las
-- filas sin `nif_organo` tampoco entran, como en `concentracion_organo` (la
-- compañera es `contrato sin comprador`; 0 de 1.648 en 5433, diseño §1). En
-- el top-3 basta con quitarlas del total del órgano (`l`): el reparto (`k`)
-- sólo llega a una fila unida a un órgano de `l`.
--
-- **Dinero propio** = `coalesce(sum(importe_propio), 0)`, como en
-- `concentracion_organo` y `solapamiento`: un lote compartido da 0 de dinero
-- propio a cada uno de sus adjudicatarios (`0029` (f)).
--
-- `euros` del top-3 es el total del órgano,
-- `sum(importe_lote) FILTER (WHERE representa_al_lote)`, el mismo
-- denominador con el que `concentracion_organo` empareja `euros_top1`; así
-- `top1 <= top3 <= euros` en cada órgano. `euros_top3` es la suma de los tres
-- mayores dineros propios entre los adjudicatarios con clave del órgano: un
-- puesto por adjudicatario (`row_number()`, el NIF desempata en `COLLATE
-- "C"`), así que un empate en el tercer puesto mete a uno y nunca a los dos.
-- Cuál de los dos entra no cambia la suma; el desempate hace que su puesto
-- sea siempre el mismo. Es NULO cuando el órgano no tiene ningún
-- adjudicatario con clave, como `euros_top1`, y entonces `adjudicatarios` es 0.
--
-- `euros_compartidos`, en las dos vistas por adjudicatario, es
-- `sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1)` del
-- adjudicatario (o del par): cada lote compartido una vez por adjudicatario.
-- Es la misma excepción por clave que `0029` (h) hace para
-- `v_metrica_solapamiento`, la única que la regla de `0029` (f) admite.
-- **Nunca se suma a `euros` ni entre filas**: en 5433 la suma entre
-- adjudicatarios da unos 9.140 millones, porque el lote de 676.960.000,00 €
-- de S2801213F cuenta una vez por cada uno de sus 39 adjudicatarios (diseño
-- §1). "Compartido" se escribe `adjudicatarios_del_lote > 1`, nunca como el
-- nulo de `importe_propio` (`0029` (g)).
--
-- `organo_principal` es el órgano con más dinero propio del adjudicatario,
-- con el empate por `nif_organo` en `COLLATE "C"`, y `euros_organo_principal`
-- ese dinero. Un adjudicatario que sólo tiene lotes compartidos tiene
-- `euros = 0` y `euros_organo_principal = 0`, y su par se imprime
-- `principal = 0/0 = sin denominador`; su `organo_principal` es NULO, porque
-- ningún órgano le da dinero propio, y el NIF más bajo se leería como un
-- principal de verdad.
--
-- ## (c) Los pares cuentan contratos, anuncios y meses (DA5-3)
--
-- `contratos` son filas, como en todas las métricas; `anuncios`, los
-- `documento_id` distintos. Dos lotes de una licitación ganados por el mismo
-- adjudicatario son 2 contratos y 1 anuncio (89 pares en 5433): una
-- repetición dentro de una licitación, no entre licitaciones.
--
-- `meses_distintos` cuenta los meses de PUBLICACIÓN distintos de los anuncios
-- del par (`v_anuncio_publicado`, la fecha que `0033` dio a los contratos).
-- Sale de su propio agregado, sobre los (par, anuncio) distintos, unido después
-- por el par: así un anuncio con dos días nunca infla `contratos` ni `euros`
-- (la razón de la forma `IN` de `0033` (c)). Un anuncio sin fila en L0 no
-- añade ningún mes: un par con alguno así cuenta sólo los meses que se
-- conocen, y uno sin ningún día conocido sigue estando (el `LEFT JOIN`) con
-- `meses_distintos` NULO, nunca 0, porque lo que falta se nombra y no se
-- imprime como cero. 0 anuncios así en 5433 (diseño §1); su compañera, si
-- hace falta, va con las de periodo de `v_cobertura` (A8b).
--
-- ## (d) El periodo (DA5-4)
--
-- Cada lectura de `v_adjudicacion` lleva el predicado de `0033` (c) tal cual
-- (primer brazo "sin periodo"), sobre las filas que agrega: un lote entra o
-- sale entero, y el top-3, el órgano principal y `meses_distintos` se
-- calculan DENTRO del periodo. La única excepción es la lista de (par,
-- anuncio) de `meses_distintos` (`d`): ahí el periodo va sobre el DÍA, no
-- sobre la fila de `v_adjudicacion`. Un día del periodo sólo puede ser de un
-- anuncio que el predicado deja entrar, así que filtrar también la fila no
-- cambiaría ninguna cifra (visto: con ese predicado quitado, todos los tests
-- siguieron verdes); y si un anuncio tuviera dos días en dos meses (0 en
-- 5433), con un periodo de un mes cuenta sólo el suyo, aunque entre por los
-- dos (`0033` (b)). `d` tampoco lleva `nif_organo IS NOT NULL` ni `NOT
-- adjudicatario_sin_clave`: sólo llega a una fila unida a un par de `r`, que
-- ya los lleva, así que tampoco cambiarían nada. Sin periodo, cada vista da
-- todo lo cargado.
--
-- ## (e) Lo que no cambia
--
-- Ninguna vista ni tabla de antes, y esta migración no escribe datos. Una
-- vista dentro de otra se lee con los permisos de su dueño, así que el rol de
-- las páginas sólo necesita el `GRANT` sobre estas tres, no sobre `v_periodo`
-- ni `v_anuncio_publicado`. Una vez aplicada en 5433 se congela; un cambio
-- posterior es un `CREATE OR REPLACE` en otra migración.

CREATE VIEW v_metrica_concentracion_organo_top3 AS
SELECT 'contratos'::text AS libro,
       l.nif_organo,
       coalesce(k.adjudicatarios, 0) AS adjudicatarios,
       l.euros,
       k.euros_top3
FROM (SELECT nif_organo,
             sum(importe_lote) FILTER (WHERE representa_al_lote) AS euros
        FROM v_adjudicacion
        CROSS JOIN v_periodo AS p
       WHERE nif_organo IS NOT NULL
         AND ((p.desde IS NULL AND p.hasta IS NULL)
              OR documento_id IN (SELECT f.documento_id
                                    FROM v_anuncio_publicado AS f
                                    CROSS JOIN v_periodo AS q
                                   WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                     AND (q.hasta IS NULL OR f.fecha < q.hasta)))
       GROUP BY nif_organo) AS l
LEFT JOIN (SELECT nif_organo,
                  count(*)                              AS adjudicatarios,
                  sum(euros) FILTER (WHERE puesto <= 3) AS euros_top3
             FROM (SELECT nif_organo,
                          euros,
                          row_number() OVER (PARTITION BY nif_organo
                                             ORDER BY euros DESC, nif COLLATE "C") AS puesto
                     FROM (SELECT nif_organo,
                                  upper(nif_adjudicatario)         AS nif,
                                  coalesce(sum(importe_propio), 0) AS euros
                             FROM v_adjudicacion
                             CROSS JOIN v_periodo AS p
                            WHERE NOT adjudicatario_sin_clave
                              AND ((p.desde IS NULL AND p.hasta IS NULL)
                                   OR documento_id IN (SELECT f.documento_id
                                                         FROM v_anuncio_publicado AS f
                                                         CROSS JOIN v_periodo AS q
                                                        WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                                          AND (q.hasta IS NULL OR f.fecha < q.hasta)))
                            GROUP BY nif_organo, upper(nif_adjudicatario)) AS a) AS b
            GROUP BY nif_organo) AS k
  ON k.nif_organo = l.nif_organo;

CREATE VIEW v_metrica_dependencia_adjudicatario AS
SELECT 'contratos'::text AS libro,
       nif,
       sum(contratos)::bigint  AS contratos,
       count(*)                AS organos,
       sum(euros)              AS euros,
       max(euros)              AS euros_organo_principal,
       CASE WHEN max(euros) > 0
            THEN (array_agg(nif_organo ORDER BY euros DESC, nif_organo COLLATE "C"))[1]
       END                     AS organo_principal,
       sum(euros_compartidos)  AS euros_compartidos
FROM (SELECT upper(nif_adjudicatario)         AS nif,
             nif_organo,
             count(*)                         AS contratos,
             coalesce(sum(importe_propio), 0) AS euros,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                              AS euros_compartidos
        FROM v_adjudicacion
        CROSS JOIN v_periodo AS p
       WHERE nif_organo IS NOT NULL
         AND NOT adjudicatario_sin_clave
         AND ((p.desde IS NULL AND p.hasta IS NULL)
              OR documento_id IN (SELECT f.documento_id
                                    FROM v_anuncio_publicado AS f
                                    CROSS JOIN v_periodo AS q
                                   WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                     AND (q.hasta IS NULL OR f.fecha < q.hasta)))
       GROUP BY upper(nif_adjudicatario), nif_organo) AS r
GROUP BY nif;

CREATE VIEW v_metrica_pares_organo_adjudicatario AS
SELECT 'contratos'::text AS libro,
       r.nif_organo,
       r.nif,
       r.contratos,
       r.anuncios,
       m.meses_distintos,
       r.euros,
       r.euros_compartidos
FROM (SELECT nif_organo,
             upper(nif_adjudicatario)         AS nif,
             count(*)                         AS contratos,
             count(DISTINCT documento_id)     AS anuncios,
             coalesce(sum(importe_propio), 0) AS euros,
             coalesce(sum(importe_lote) FILTER (WHERE adjudicatarios_del_lote > 1), 0)
                                              AS euros_compartidos
        FROM v_adjudicacion
        CROSS JOIN v_periodo AS p
       WHERE nif_organo IS NOT NULL
         AND NOT adjudicatario_sin_clave
         AND ((p.desde IS NULL AND p.hasta IS NULL)
              OR documento_id IN (SELECT f.documento_id
                                    FROM v_anuncio_publicado AS f
                                    CROSS JOIN v_periodo AS q
                                   WHERE (q.desde IS NULL OR f.fecha >= q.desde)
                                     AND (q.hasta IS NULL OR f.fecha < q.hasta)))
       GROUP BY nif_organo, upper(nif_adjudicatario)) AS r
LEFT JOIN (SELECT d.nif_organo,
                  d.nif,
                  count(DISTINCT date_trunc('month', f.fecha)) AS meses_distintos
             FROM (SELECT DISTINCT nif_organo,
                                   upper(nif_adjudicatario) AS nif,
                                   documento_id
                     FROM v_adjudicacion) AS d
             JOIN v_anuncio_publicado AS f ON f.documento_id = d.documento_id
             CROSS JOIN v_periodo AS q
            WHERE (q.desde IS NULL OR f.fecha >= q.desde)
              AND (q.hasta IS NULL OR f.fecha < q.hasta)
            GROUP BY d.nif_organo, d.nif) AS m
  ON m.nif_organo = r.nif_organo AND m.nif = r.nif;
