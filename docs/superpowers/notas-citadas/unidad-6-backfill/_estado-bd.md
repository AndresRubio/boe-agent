# Cited excerpts — `unidad-6-backfill/_estado-bd.md`

Source: `.superpowers/sdd/unidad-6-backfill/_estado-bd.md`, ignored by git, last modified 2026-09-13.
Copied 2026-10-16: **the whole file**. Why these copies
exist, and how far to trust them: [`../README.md`](../README.md).

## The whole file

Cited by: `tests/bdd/test_backfill.py:470`, `tests/comandos/test_barrido.py:1827`.

Source lines 1–49:

~~~~~text
# Estado de la base de datos persistente — medido por el coordinador, 2026-09-13

Medido, no recordado. Contenedor `boe-agent-db-1` (`pgvector/pgvector:pg16`),
`Up 2 days (healthy)`, volumen persistente `boe_pgdata`, puerto **5433**
(el DSN por defecto de `db/conexion.py` apunta al 5432: el desajuste es
deliberado y está documentado en `docker-compose.yml`; hace falta
`BOE_AGENT_DSN=postgresql://boe:boe@localhost:5433/boe`).

## Migraciones aplicadas

```
0001_migracion            2026-09-11 17:27:28+00
0002_taxonomias           2026-09-11 17:27:28+00
0003_coherencia_temporal  2026-09-11 22:54:06+00
0004_l0_paginas           2026-09-12 06:35:57+00
0005_l0_page_size         2026-09-12 06:53:48+00
0006_conteos_dia          2026-09-12 09:09:17+00
```

**`0007_l1_concesiones` y `0008_entidades` no están aplicadas.** No existen
`concesion`, `cuarentena`, `entidad` ni `entidad_nombre`. Sigue siendo cierto lo
que dijo la unidad 5: aplicarlas congela su checksum —fichero entero, comentarios
incluidos— para siempre.

## Volumen

| tabla | filas | ventanas |
|---|---|---|
| `l0_paginas` | 4 | 2026-09-03 → 2026-09-05 (3 días distintos) |
| `conteos_dia` | 12 | 2026-09-03 → 2026-09-05 |

Tamaño de la base entera: **9.383 kB**. `accion` en el libro de conteos:
`sin_cambios` 9, `ingerida` 2, `repaginada` 1. Ni un `fallo`, ni una `vacia`.

**De 2025 no hay absolutamente nada.** El backfill arranca de cero.

## Lo que esto cambia para la unidad 6

1. La base persistente es **un cuaderno de borrador, no un activo**: 9 MB y tres
   días de 2026. El coste de perderla es cercano a cero, y eso agranda el abanico
   de opciones que se le pueden ofrecer al propietario sobre `0007`/`0008`.
2. `conteos_dia.accion` admite `'vacia'` y `'fallo'` como valores distintos, y un
   día jamás intentado **no tiene fila**. Los tres estados que la restricción 6
   exige distinguir *parecen* representables. Que el código los distinga de verdad
   es otra cosa, y es pregunta del mapa de costuras — no la doy por buena aquí.
3. Ni un `fallo` ni una `vacia` registrados en doce observaciones: las dos ramas
   que más van a importar a 365 días **no tienen ni una instancia real todavía**.
   Es la cara 4 del defecto de la casa —una rama a la que no llega población—
   esperando a la unidad 6.
~~~~~
