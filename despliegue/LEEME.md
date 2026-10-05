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

## La demo empaquetada (web + copia)

`web` es la imagen de `despliegue/Dockerfile` (sin datos ni modelo dentro) y escucha en
`127.0.0.1:8000`. Espera a que `db` esté sana y lee sólo los DSN de los dos roles. El modelo
es el Ollama del Mac, al que llega por `host.docker.internal:11434`: Docker en macOS no ve la
GPU. Ese Ollama tiene que aceptar conexiones desde Docker y tener el modelo bajado.

```bash
BOE_DEMO_MODELO=gemma4:latest docker compose -f despliegue/docker-compose.demo.yml up -d --build
docker compose -f despliegue/docker-compose.demo.yml logs web | tail -5   # esperar "modelo … listo"
```

`BOE_DEMO_MODELO` elige el modelo. Sin ella `web` sale con 2 y la nombra; el resto de
`docker compose` (`down`, `logs`, `up -d db`) funciona igual. Con el volumen vacío, el primer
`up` restaura el volcado y aplica los roles antes de que `web` arranque.

Para parar: `docker compose -f despliegue/docker-compose.demo.yml down` (sin `-v`) quita los
contenedores y guarda la copia; `stop web` sólo para la web. Para descargar el modelo del
Ollama: `curl -s http://localhost:11434/api/generate -d '{"model":"gemma4:latest","keep_alive":0}'`.
