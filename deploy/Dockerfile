# The images of the demo and of the scheduled pipeline. No data and no model inside.
#
# `web` goes last: `docker compose build web` and the AWS boot build the default target, which is
# the last stage. The pipeline's image is built with `--target pipeline`.

FROM ghcr.io/astral-sh/uv:0.11-python3.12-trixie-slim AS base
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
COPY src ./src
RUN uv sync --frozen --extra web

# The PostgreSQL 16 client comes from PGDG: trixie carries 17 and the databases are 16.
FROM base AS pipeline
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
COPY migrations ./migrations
COPY deploy/demo_roles.sql ./deploy/demo_roles.sql
ARG COMMIT
ENV BOE_PIPELINE_IMAGE=$COMMIT BOE_PIPELINE_DATA=/data
CMD ["uv", "run", "--no-sync", "python", "-m", "boe_agent.commands.pipeline"]

FROM base AS web
EXPOSE 8000
CMD ["uv", "run", "--no-sync", "python", "-m", "boe_agent.commands.web", "--host", "0.0.0.0"]
