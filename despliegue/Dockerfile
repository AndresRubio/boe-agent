# Las imágenes de la demo y de la tubería programada, tres etapas de un mismo fichero.
# Ni datos ni modelo dentro: la base es el servicio `db` y el modelo, el Ollama del Mac.
#
# `web` va la última: `docker compose build web` y el arranque de AWS construyen el
# destino por defecto, que es la última etapa, y siguen recibiendo la imagen de siempre.
# La de la tubería se pide con `--target tuberia` (diseño T2 §2.7).

# La base común: el entorno de Python con las dependencias de la web (diseño 2026-10-01-demo-web §7).
FROM ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim AS base
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --frozen --extra web

# La tubería: la base más las herramientas del cliente 16 de PostgreSQL y las migraciones.
# Por qué el repositorio PGDG: trixie trae el cliente 17 y las bases son 16.
# Por qué las migraciones: `DIRECTORIO_POR_DEFECTO` es `/app/migraciones` y la base no lo trae.
FROM base AS tuberia
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt trixie-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*
COPY migraciones ./migraciones
COPY despliegue/roles_demo.sql ./despliegue/roles_demo.sql
ARG COMMIT
ENV BOE_TUBERIA_IMAGEN=$COMMIT BOE_TUBERIA_DATOS=/datos
CMD ["uv", "run", "--no-sync", "python", "-m", "boe_agent.comandos.tuberia"]

# La web de la demo.
FROM base AS web
EXPOSE 8000
CMD ["uv", "run", "--no-sync", "python", "-m", "boe_agent.comandos.web", "--host", "0.0.0.0"]
