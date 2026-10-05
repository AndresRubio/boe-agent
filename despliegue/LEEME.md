# La copia de la demo (127.0.0.1:5434)

La demo lee una **copia** de la base de desarrollo (5433), nunca 5433. La copia
se restaura de un `pg_dump` al primer arranque de un volumen vacío y lleva los
dos roles de `roles_demo.sql` (diseño `docs/superpowers/specs/2026-10-01-demo-web-design.md` §3).

## Hacer el volcado

Sólo lee 5433. Deja fuera `chunk` (DW-14).

```bash
mkdir -p despliegue/datos
docker exec boe-agent-db-1 pg_dump -Fc --exclude-table=chunk -U boe -d boe > despliegue/datos/boe_demo.dump
```

`despliegue/datos/` no se versiona.

## Arrancar y parar

```bash
docker compose -f despliegue/docker-compose.demo.yml up -d db
docker compose -f despliegue/docker-compose.demo.yml ps     # esperar a "healthy"
docker compose -f despliegue/docker-compose.demo.yml stop
```

Antes del primer `up`, el volcado tiene que estar en `despliegue/datos/`: sin él la
restauración falla. `down` sin `-v` quita el contenedor y guarda los datos.

`healthy` llega cuando la restauración y los roles han terminado. Si no llega,
`docker compose -f despliegue/docker-compose.demo.yml logs db` dice por qué.

## Rehacerla desde cero

Hace falta tras un volcado nuevo o un cambio en `roles_demo.sql`: los scripts
de `initdb/` sólo corren con el volumen vacío.

```bash
docker compose -f despliegue/docker-compose.demo.yml down -v
docker compose -f despliegue/docker-compose.demo.yml up -d db
```

`down -v` borra sólo el volumen de la demo (`boe-demo_boe_demo_pgdata`), nunca
el de 5433.

## Conexiones

- Páginas: `postgresql://boe_demo_paginas:boe_demo_paginas@localhost:5434/boe`
- Chat: `postgresql://boe_demo_chat:boe_demo_chat@localhost:5434/boe`

Las claves por defecto se cambian con `BOE_DEMO_CLAVE_ADMIN` (el dueño, `boe`),
`BOE_DEMO_CLAVE_PAGINAS` y `BOE_DEMO_CLAVE_CHAT`, antes del primer arranque.
